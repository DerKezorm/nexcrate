"""The change marker of the library (N13).

A program fetches the whole library once and afterwards only what changed since a number. Radarr and Sonarr have
nothing like it, so a program pulls their whole library every minute.

**How.** A background job renders every title the way ``/api/v1/titles`` lists it and hashes that. A title whose hash
differs from the stored one gets the next running number; a title that went away keeps its row as a gravestone with a
number of its own. So the number moves exactly when what a program would read has changed, whoever changed it and by
which way: an import, a download, the owner, or a statement that never touches the ORM.

⚠️ Deliberately no database trigger and no ``updated_at``: both hang on every writer remembering them, and a marker
that misses one change makes a program show a stale badge for good, with nobody noticing. The price is a delay: a
change shows after the next look, some seconds later. The same look writes ``title.*`` and ``version.*`` events into
the feed, in the same transaction as the numbers.

⚠️ The job only reads the big tables and writes its own small one in one short transaction, so nothing waits for it
(N37). After a look that took long the next one waits in proportion, but never longer than ``MAX_REST_SECONDS``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session as OrmSession

from ... import db as database
from ...models import Artist, Title, TitleChange, utcnow
from . import TITLE_KINDS, events, titles

logger = logging.getLogger("nexcrate.api_v1")

JOB_NAME = "api_title_changes"
INTERVAL_SECONDS = 10
#: After a look the next one waits this many times as long as the look took, at least the interval.
REST_FACTOR = 20
#: ⚠️ And never longer than this. On 25.09.2026 a look took minutes while box sets were filed and requests queued for
#: the lock; twenty times that stopped the list for about 70 minutes, and the other programs showed albums that had
#: arrived long before as still wanted. Under load a look is slow because it waits, not because it works.
MAX_REST_SECONDS = 120.0
#: A look slower than this is named in the log with its rest; a quicker one speaks on debug only.
SLOW_LOOK_SECONDS = 30.0
#: Titles rendered at once.
CHUNK = 2000
PAGE_DEFAULT = 500
PAGE_MAX = 2000
#: How long a gravestone stays. A program that comes back later than this starts over (``marker_too_old``).
GRAVESTONE_DAYS = 90

SETTING_SEQ = "api_change_seq"
#: The highest number of a gravestone that was cleared away: a marker below it may have missed a removal.
SETTING_FLOOR = "api_change_floor"

#: How long the next page of a full read may take, and how many page ends are remembered at once (``_FullReads``).
FULL_READ_SECONDS = 3600.0
FULL_READ_MAX = 5000

_not_before = 0.0


class _FullReads:
    """Where the pages of running full reads ended.

    ⚠️ A number below the floor can mean two things. It is the marker of a program that was away for long and may have
    missed a removal, or the next page of a full read that began a moment ago: a title nothing happened to keeps its
    number for years, so most of a library lies below the floor once the first gravestone was cleared away. Until
    1.11.0 both got ``marker_too_old``, and a library of more than one page could not be read any more.

    The second one misses nothing: what is removed while it reads gets a gravestone with a higher number than any the
    program was given. So exactly the numbers a full read handed out are let through, per key and kind, for a while.

    In memory on purpose: nexcrate runs as one process (``--workers 1``). After a restart in the middle of a read the
    program gets ``marker_too_old`` once, starts over at 0 and gets through.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        #: (key, kind, number) and when it runs out; the oldest first, as every entry lives equally long.
        self._ends: OrderedDict[tuple[int, str | None, int], float] = OrderedDict()

    def remember(self, reader: int, kind: str | None, number: int) -> None:
        now = time.monotonic()
        entry = (reader, kind, number)
        with self._lock:
            self._ends[entry] = now + FULL_READ_SECONDS
            self._ends.move_to_end(entry)
            while self._ends and (len(self._ends) > FULL_READ_MAX or next(iter(self._ends.values())) <= now):
                self._ends.popitem(last=False)

    def knows(self, reader: int, kind: str | None, number: int) -> bool:
        with self._lock:
            return self._ends.get((reader, kind, number), 0.0) > time.monotonic()

    def clear(self) -> None:
        with self._lock:
            self._ends.clear()


_full_reads = _FullReads()


def reset() -> None:
    global _not_before
    _not_before = 0.0
    _full_reads.clear()


def fingerprint(item: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(item, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _number(db: OrmSession, key: str) -> int:
    stored = database.get_setting(db, key, "0")
    return int(stored) if stored.isdigit() else 0


def look(db: OrmSession, moment: datetime | None = None) -> int:
    """Compare every title with its stored hash and number what changed. Returns how many numbers it gave; commits."""
    now = moment or utcnow()
    known = {row.title_id: row for row in db.scalars(select(TitleChange))}
    live_ids = list(
        db.scalars(
            select(Title.id).where(Title.kind.in_(TITLE_KINDS), titles.NAMEABLE, titles.NOT_ADDING).order_by(Title.id)
        )
    )
    # Artists stand under the negative of their row number; the collective one is no artist, and one being added is
    # listed once it is complete.
    live_ids += [
        -artist_id
        for artist_id in db.scalars(
            select(Artist.id).where(Artist.is_various.is_(False), Artist.id.not_in(titles.ADDING_ARTISTS))
        )
    ]
    seq = _number(db, SETTING_SEQ)
    given = 0

    # Removals first: a title that was removed and added again between two looks has a new row number, and a program
    # must read "gone" before "there".
    live = set(live_ids)
    # The very first look numbers a library that was there before: that is no news for the event feed.
    seeding = not known
    filled = 0
    for title_id, row in known.items():
        if title_id not in live and row.removed_at is None:
            seq += 1
            given += 1
            row.seq = seq
            row.removed_at = now
            row.fingerprint = ""
            events.title_removed(db, row.kind, row.ref, seq, now)

    for start in range(0, len(live_ids), CHUNK):
        chunk = live_ids[start : start + CHUNK]
        for title_id, item in titles.items(db, chunk).items():
            digest = fingerprint(item)
            row = known.get(title_id)
            versions = events.version_ids(item)
            if row is not None and row.removed_at is None and row.fingerprint == digest:
                if row.versions is None:
                    # The first look after V3: what the event feed compares the versions with next time.
                    row.versions = versions
                    filled += 1
                continue
            seq += 1
            given += 1
            if not seeding:
                is_new = row is None or row.removed_at is not None
                events.title_seen(db, item, title_id, seq, None if row is None else row.versions, is_new, now)
            if row is None:
                db.add(
                    TitleChange(
                        title_id=title_id,
                        kind=item["kind"],
                        ref=item["ref"],
                        seq=seq,
                        fingerprint=digest,
                        versions=versions,
                    )
                )
            else:
                row.kind, row.ref = item["kind"], item["ref"]
                row.seq, row.fingerprint, row.removed_at, row.versions = seq, digest, None, versions

    cleared = _clear_gravestones(db, now)
    if given or cleared or filled:
        database.set_setting(db, SETTING_SEQ, str(seq))
        db.commit()
    else:
        db.rollback()
    return given


def _clear_gravestones(db: OrmSession, now: datetime) -> int:
    limit = now - timedelta(days=GRAVESTONE_DAYS)
    highest = db.scalar(select(func.max(TitleChange.seq)).where(TitleChange.removed_at < limit))
    if highest is None:
        return 0
    database.set_setting(db, SETTING_FLOOR, str(max(int(highest), _number(db, SETTING_FLOOR))))
    result = db.execute(delete(TitleChange).where(TitleChange.removed_at < limit))
    return int(result.rowcount or 0)


def run_job() -> None:
    """One look, unless the last one took so long that it is not due yet."""
    global _not_before
    if time.monotonic() < _not_before:
        return
    started = time.monotonic()
    with database.SessionLocal() as db:
        given = look(db)
    took = time.monotonic() - started
    rest = min(MAX_REST_SECONDS, max(0.0, took * REST_FACTOR - INTERVAL_SECONDS))
    _not_before = time.monotonic() + rest
    if took > SLOW_LOOK_SECONDS:
        logger.info("The library marker took %.0f s, %d titles moved; the next look in %.0f s", took, given, rest)
    elif given:
        logger.debug("The library marker moved for %d titles in %.2fs", given, took)


class MarkerTooOld(Exception):
    """The marker lies below a removal that was cleared away; the program has to start over at 0."""


def since(db: OrmSession, after: int, kind: str | None, limit: int, reader: int) -> dict[str, Any]:
    """What changed after a number, oldest change first: titles as listed, and what went away.

    ``next_after`` is the number to ask with next; ``more`` says whether to ask again at once. ``after=0`` is the
    whole library, and ``reader`` (the row number of the key) tells its next pages from an old marker. Raises
    ``MarkerTooOld``.
    """
    full = after == 0 or _full_reads.knows(reader, kind, after)
    if not full and after < _number(db, SETTING_FLOOR):
        raise MarkerTooOld
    # Before the rows: whatever carries a number up to this one is among them then.
    latest = _number(db, SETTING_SEQ)
    size = max(1, min(limit, PAGE_MAX))
    conditions = [TitleChange.seq > after]
    if kind:
        conditions.append(TitleChange.kind == kind)
    if after == 0:
        # Whoever starts over needs no gravestones.
        conditions.append(TitleChange.removed_at.is_(None))
    rows = list(db.scalars(select(TitleChange).where(*conditions).order_by(TitleChange.seq).limit(size + 1)))
    more = len(rows) > size
    rows = rows[:size]
    rendered = titles.items(db, [row.title_id for row in rows if row.removed_at is None])
    changed: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    for row in rows:
        if row.removed_at is not None:
            removed.append({"kind": row.kind, "ref": row.ref, "seq": row.seq})
            continue
        item = rendered.get(row.title_id)
        if item is None:
            # Gone since the last look; the next look gives it its gravestone.
            continue
        changed.append({"seq": row.seq, **item})
    next_after = rows[-1].seq if rows else after
    if rows:
        latest = max(latest, next_after)
    if not more:
        # ⚠️ Not the number of the last row: the last change of a kind can lie below the floor, and a program that has
        # just read everything would get ``marker_too_old`` with its next question, again and again.
        next_after = max(next_after, latest)
    elif full:
        _full_reads.remember(reader, kind, next_after)
    return {
        "items": changed,
        "removed": removed,
        "next_after": next_after,
        "more": more,
        "latest": latest,
    }
