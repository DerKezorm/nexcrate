"""After the owner changed which edition of an album nexcrate aims for (``editions``): the albums there are follow.

* An album without files: the rule runs again, as after any change of the rule.
* An album with files that lacks tracks of a target the rule chose: with "keep what is complete" the target goes to
  the release its files fit completely (``target_follow``), and with the standard edition preferred it goes to that
  one when it is the smaller release. **Never the other way**: an album is not made incomplete by a setting.
* The owner's own targets and a source's stay.
* Cards that asked about another release (``album_fits_other_release``) are answered when their album is complete now.

It runs in the background, in short writes, once after each change. The request is taken off only when the run is
through, so one a restart cut off starts again; everything it does may be done twice.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ...db import SessionLocal, get_setting, set_setting
from ...models import Download, Title, Version, utcnow
from . import editions, store, target, target_follow

logger = logging.getLogger("nexcrate.music")

JOB_NAME = "music target change"
INTERVAL_SECONDS = 10
#: When the change was asked for; empty while nothing waits.
SETTING_DUE = "music_target_change_due"
SETTING_LAST = "music_target_change_last"
#: Albums per write.
CHUNK = 50


def request(db: OrmSession) -> None:
    """Stage the run; the caller commits."""
    set_setting(db, SETTING_DUE, utcnow().isoformat())


def status(db: OrmSession) -> dict[str, Any]:
    last = get_setting(db, SETTING_LAST)
    return {"applying": bool(get_setting(db, SETTING_DUE)), "last": json.loads(last) if last else None}


def _without_files(language: str) -> None:
    with SessionLocal() as db:
        ids = list(
            db.scalars(
                select(Title.id)
                .where(Title.kind == "album", Title.releases_state == "tracks")
                .order_by(Title.id)
            )
        )
    for start in range(0, len(ids), CHUNK):
        with SessionLocal() as db:
            for title in db.scalars(select(Title).where(Title.id.in_(ids[start : start + CHUNK]))):
                store.refresh_targets_of_title(db, title, moment=utcnow(), language=language)
            db.commit()


def _incomplete() -> list[tuple[int, int]]:
    """Albums with files that lack tracks of a target the rule chose, of nexcrate's own versions."""
    with SessionLocal() as db:
        rows = db.scalars(
            select(Version)
            .join(Title, Title.id == Version.title_id)
            .where(
                Title.kind == "album",
                Version.has_file.is_(True),
                Version.source_id.is_(None),
                Version.target_release_id.is_not(None),
            )
            .order_by(Version.id)
        )
        return [
            (row.title_id, row.id)
            for row in rows
            if row.target_set_by in target_follow.MOVABLE and store.incomplete(row)
        ]


def _to_the_standard(db: OrmSession, title: Title, version: Version, language: str) -> bool:
    candidates = {item.id: item for item in store.candidates_of(db, title.id)}
    definition = store.definition(db)
    choice = target.choose(
        list(candidates.values()), store.countries_of(db, definition, language), target.STANDARD
    )
    current = candidates.get(version.target_release_id)
    if choice.chosen is None or current is None or choice.chosen.music_count >= current.music_count:
        return False
    store.move_target(db, title, version, choice.chosen.id, choice.reasons, moment=utcnow())
    return True


def _move(title_id: int, version_id: int, language: str) -> bool:
    with SessionLocal() as db:
        title, version = db.get(Title, title_id), db.get(Version, version_id)
        if title is None or version is None or version.target_set_by not in target_follow.MOVABLE:
            return False
        if not store.incomplete(version):
            return False
        fit = target_follow.fit_of(db, title, version, language)
        if fit is not None and target_follow.moves(db, version, fit):
            target_follow.follow(db, title, version, fit, moment=utcnow())
        elif editions.edition(db) != target.STANDARD or not _to_the_standard(db, title, version, language):
            return False
        db.commit()
    target_follow.settle_files(title_id, version_id)
    return True


def _answer_cards() -> int:
    from ..downloads import actions, album_assigning, album_import
    from ..downloads import store as download_store

    with SessionLocal() as db:
        waiting = list(
            db.scalars(
                select(Download.id).where(
                    Download.state == "problem", Download.problem_code == target_follow.PROBLEM
                )
            )
        )
    answered = 0
    for download_id in waiting:
        with SessionLocal() as db:
            row = db.get(Download, download_id)
            version = download_store.version_of(db, row.title_id, row.version_definition_id) if row else None
            if row is None or version is None or not version.has_file or store.incomplete(version):
                continue
            row.absent_count = album_import._short_of_target(version, row.absent_count or 0)
            db.commit()
        try:
            album_assigning.finish(download_id)
            answered += 1
        except actions.ActionError as exc:
            logger.info("Target change: download %d keeps its question (%s)", download_id, exc)
    return answered


def run() -> dict[str, Any]:
    with SessionLocal() as db:
        language = store.account_language(db)
        edition, keep = editions.edition(db), editions.keep_owned(db)
    _without_files(language)
    moved = failed = 0
    for title_id, version_id in _incomplete():
        try:
            moved += _move(title_id, version_id, language)
        except Exception:  # one album never stops the run
            logger.exception("Target change: album %d could not be changed", title_id)
            failed += 1
    cards = _answer_cards()
    logger.info(
        "Target change (%s, keep %s): %d albums with files moved, %d failed, %d questions answered",
        edition, keep, moved, failed, cards,
    )  # fmt: skip
    return {"at": utcnow().isoformat(), "moved": moved, "failed": failed, "answered": cards}


def run_job() -> None:
    with SessionLocal() as db:
        due = get_setting(db, SETTING_DUE)
    if not due:
        return
    done = run()
    with SessionLocal() as db:
        set_setting(db, SETTING_LAST, json.dumps(done))
        # Changed again meanwhile: the next round runs with the new choice.
        if get_setting(db, SETTING_DUE) == due:
            set_setting(db, SETTING_DUE, "")
        db.commit()
