"""Changing the folder of movies and series by hand, one version at a time or for many titles (issue 30).

The owner picks the folder the title's own folder lies in (``/media/movies``), never a path typed in; the title's
folder and everything below it keep their names. Two ways:

* **move**: the title's folder moves as a whole, on the same disk only (``folder_rules.move``).
* **place**: only the record changes, for files that lie there already. ⚠️ Nothing is copied, moved, renamed or
  deleted. It is refused unless the title really lies there: a movie's file under its name, a series folder with the
  recorded files. Files of a series that are gone from both places do not hold it back, they are counted. Afterwards
  the series folder is read again, and a movie file of another size.

Either way the folder counts as chosen by hand from then on (``own_folder``): it comes before the library rules and the
default folder. A version without files only gets the folder for its next one. A version a source feeds is left alone:
every import writes the folder Radarr or Sonarr names, so a choice here could not hold.

Watching, profile, history and the other versions stay as they are. Log lines carry ids and counts, never paths.
"""

from __future__ import annotations

import contextvars
import logging
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..db import SessionLocal
from ..models import EpisodeFile, Title, Version, VersionDefinition
from . import folder_rules, folders, own_folder
from .downloads import files

logger = logging.getLogger("nexcrate.title_folders")

Way = Literal["move", "place"]
KINDS = ("movie", "series")
#: Why a title keeps its folder. ``folder_rules.SKIPS``, and:
#: ``fed``: a source feeds the version. ``title_folder``: the chosen folder is the title's own one or lies in it.
#: ``not_there``: the title does not lie in the chosen folder. ``incomplete``: some of a series' files lie only in the
#: old folder. ``taken``: another version has these files already. ``gone``: the title or version is gone.
SKIPS = (*folder_rules.SKIPS, "fed", "title_folder", "not_there", "incomplete", "taken", "gone")
#: At most this many ids in one query.
CHUNK = 500


@dataclass(frozen=True)
class Item:
    title_id: int
    name: str
    year: int | None
    #: The folder the title's own folder lies in now, or its next file goes into; None while there is none.
    current: str | None
    #: The title's own folder below it; None for a version without files.
    folder: str | None
    by_hand: bool
    #: Why each way is closed, or None when it is open.
    move: str | None
    place: str | None
    #: Recorded files of a series that lie in neither folder.
    missing: int = 0


def _rows(db: OrmSession, definition_id: int, title_ids: Iterable[int]) -> list[tuple[Version, Title]]:
    wanted = sorted(set(title_ids))
    found: list[tuple[Version, Title]] = []
    for start in range(0, len(wanted), CHUNK):
        found.extend(
            db.execute(
                select(Version, Title)
                .join(Title, Title.id == Version.title_id)
                .where(Version.version_definition_id == definition_id, Title.id.in_(wanted[start : start + CHUNK]))
            ).tuples()
        )
    return sorted(found, key=lambda row: ((row[1].title or "").casefold(), row[1].id))


def _top(db: OrmSession, version: Version, title: Title) -> str | None:
    """The title's own folder while something of the version lies in it, else None: a movie with a file, a series with
    recorded files or with its folder still there."""
    top = folder_rules.top_of(version)
    if top is None or title.kind == "movie":
        return top if version.has_file else None
    recorded = db.scalar(select(EpisodeFile.id).where(EpisodeFile.version_id == version.id).limit(1))
    return top if recorded is not None or Path(version.root_folder or "", top).is_dir() else None


def current_folder(db: OrmSession, definition: VersionDefinition, version: Version, title: Title) -> str | None:
    return version.root_folder or folder_rules.folder_for(db, definition, title)


def _taken(db: OrmSession, version: Version, target: Path) -> bool:
    """Another version records the same file, or the same series folder, below ``target``."""
    return (
        db.scalar(
            select(Version.id).where(
                Version.id != version.id,
                Version.root_folder == str(target),
                Version.relative_path == version.relative_path,
            )
        )
        is not None
    )


def _regular(root: Path, relative: str) -> bool:
    """A regular file below ``root``, through no link that leads out of it."""
    candidate = root.joinpath(*[part for part in relative.replace("\\", "/").split("/") if part])
    path = files.resolved(candidate)
    return path is not None and path.is_file() and not files.is_link(candidate) and files.strictly_inside(path, root)


def _placeable(db: OrmSession, version: Version, title: Title, top: str, target: Path) -> tuple[str | None, int]:
    """Whether the title lies in ``target`` already: why not, and how many files of a series lie nowhere."""
    if _taken(db, version, target):
        return "taken", 0
    if title.kind == "movie":
        return (None if _regular(target, version.relative_path or "") else "not_there"), 0
    folder = target / top
    if files.is_link(folder) or not folder.is_dir():
        return "not_there", 0
    recorded = list(db.scalars(select(EpisodeFile.relative_path).where(EpisodeFile.version_id == version.id)))
    lost = [relative for relative in recorded if not _regular(folder, relative)]
    if recorded and len(lost) == len(recorded):
        return "not_there", 0
    before = Path(version.root_folder or "") / top
    if any(_regular(before, relative) for relative in lost):
        return "incomplete", 0
    return None, len(lost)


def _look(db: OrmSession, definition: VersionDefinition, version: Version, title: Title, target: Path) -> Item:
    """What each way would do with one title. Reads only."""
    current, top = current_folder(db, definition, version, title), _top(db, version, title)

    def item(move: str | None, place: str | None, missing: int = 0) -> Item:
        by_hand = version.source_id is None and own_folder.of(db, version.id) is not None
        return Item(title.id, title.title, title.year, current, top, by_hand, move, place, missing)

    if version.source_id is not None:
        return item("fed", "fed")
    if top is None:
        # Nothing lies anywhere yet: both ways only set where the next file goes.
        return item(None, None)
    here = folders.resolved(version.root_folder or "")
    if here is not None and here == target:
        # It lies there: both ways only keep it there.
        return item(None, None)
    if target.name == top or (here is not None and target.is_relative_to(here / top)):
        return item("title_folder", "title_folder")
    place, missing = _placeable(db, version, title, top, target)
    return item(folder_rules.blocked(db, version, str(target)), place, missing)


def groups(db: OrmSession, kind: str, title_ids: Iterable[int]) -> list[dict[str, Any]]:
    """The versions and folders these titles lie in now, the largest group first; ``fed`` versions apart."""
    found: dict[tuple[int, str | None], list[int]] = {}
    fed: dict[int, int] = {}
    definitions = list(
        db.scalars(select(VersionDefinition).where(VersionDefinition.kind == kind).order_by(VersionDefinition.id))
    )
    wanted = list(title_ids)
    for definition in definitions:
        for version, title in _rows(db, definition.id, wanted):
            if version.source_id is not None:
                fed[definition.id] = fed.get(definition.id, 0) + 1
                continue
            folder = current_folder(db, definition, version, title)
            found.setdefault((definition.id, str(Path(folder)) if folder else None), []).append(title.id)
    labels = {definition.id: definition.label for definition in definitions}
    listed = [
        {"version_id": definition_id, "label": labels[definition_id], "folder": folder, "title_ids": ids, "fed": 0}
        for (definition_id, folder), ids in found.items()
    ]
    listed.sort(key=lambda group: (-len(group["title_ids"]), group["label"], group["folder"] or ""))
    listed.extend(
        {"version_id": definition_id, "label": labels[definition_id], "folder": None, "title_ids": [], "fed": count}
        for definition_id, count in sorted(fed.items())
    )
    return listed


def preview(db: OrmSession, definition: VersionDefinition, title_ids: Iterable[int], raw: str) -> dict[str, Any]:
    """Where each title would lie in the chosen folder and what stands against it. Nothing changes."""
    target = Path(folders.check_version_folder(db, definition, raw))
    items = [_look(db, definition, version, title, target) for version, title in _rows(db, definition.id, title_ids)]
    return {"folder": str(target), "titles": items}


def apply(definition_id: int, title_ids: list[int], raw: str, way: Way) -> dict[str, Any]:
    """Give these titles the chosen folder, one by one in transactions of their own; each changes whole or stays."""
    from .mediaservers import notify

    with SessionLocal() as db:
        definition = db.get(VersionDefinition, definition_id)
        assert definition is not None
        kind = definition.kind
        target = Path(folders.check_version_folder(db, definition, raw))
        own_folder.sweep(db)
        db.commit()
    changed: list[int] = []
    left: list[dict[str, Any]] = []
    touched: list[Path] = []
    again: list[int] = []
    for title_id in dict.fromkeys(title_ids):
        with SessionLocal() as db:
            skip, version_id, before = _change(db, definition_id, title_id, target, way)
        if skip is not None:
            left.append({"title_id": title_id, "skip": skip})
            continue
        changed.append(title_id)
        if before is not None:
            touched.extend((before, target / before.name))
            if way == "place" and version_id is not None:
                again.append(version_id if kind == "series" else title_id)
    logger.info(
        "Version definition %d: folder chosen by hand for %d titles (%s), %d stay",
        definition_id, len(changed), way, len(left),
    )  # fmt: skip
    if touched:
        notify.request(kind, touched)
    if again:
        _read_again(kind, definition_id, again)
    return {"changed": changed, "left": left}


def _change(
    db: OrmSession, definition_id: int, title_id: int, target: Path, way: Way
) -> tuple[str | None, int | None, Path | None]:
    """One title: why it stayed, its version, and the title folder it left (None when only the choice changed)."""
    from .rename import guard

    rows = _rows(db, definition_id, [title_id])
    definition = db.get(VersionDefinition, definition_id)
    if not rows or definition is None:
        return "gone", None, None
    version, title = rows[0]
    version_id = version.id
    item = _look(db, definition, version, title, target)
    skip = item.move if way == "move" else item.place
    if skip is not None:
        return skip, version_id, None
    here = folders.resolved(version.root_folder or "")
    lies_there = item.folder is None or here == target
    before = None if lies_there or item.folder is None else Path(version.root_folder or "") / item.folder
    if way == "move" and before is not None:
        skip = folder_rules.move(
            db, definition, version, str(target), "folder_moved",
            lambda: own_folder.choose(db, version_id, str(target)),
        )  # fmt: skip
        return skip, version_id, before if skip is None else None
    try:
        with guard.renaming([title_id]):
            folder_rules.record(db, definition, version, str(target), "folder_set")
            own_folder.choose(db, version_id, str(target))
            db.commit()
    except guard.Busy:
        return "busy", version_id, None
    return None, version_id, before


def automatic(db: OrmSession, definition: VersionDefinition, title_ids: Iterable[int]) -> list[int]:
    """Back to the library rules and the default folder. A title with files stays where it lies, and "move by the
    rules" may take it along again; one without files gets its next file where the rules say. Commits."""
    done: list[int] = []
    for version, title in _rows(db, definition.id, title_ids):
        if version.source_id is not None or own_folder.of(db, version.id) is None:
            continue
        own_folder.forget(db, version.id)
        db.flush()
        if _top(db, version, title) is None:
            version.root_folder = None
            if title.kind == "series":
                version.relative_path = None
        folder = current_folder(db, definition, version, title) or ""
        kept = version.root_folder
        folder_rules.record(db, definition, version, folder, "folder_automatic")
        version.root_folder = kept
        done.append(title.id)
    db.commit()
    logger.info("Version definition %d: %d titles follow the library rules again", definition.id, len(done))
    return done


# --- Reading again -------------------------------------------------------------------------------------------------- #

_threads: list[threading.Thread] = []


def _read_again(kind: str, definition_id: int, ids: list[int]) -> None:
    """What lies in the new folder, in the background: series folders through their own queue (``ids`` are versions),
    movies here (``ids`` are titles)."""
    if kind == "series":
        from .series import folder_read

        folder_read.enqueue(ids)
        return
    thread = threading.Thread(
        target=contextvars.copy_context().run, args=(_read_movies, definition_id, ids), name="title-folder-read",
        daemon=True,
    )  # fmt: skip
    _threads[:] = [existing for existing in _threads if existing.is_alive()]
    _threads.append(thread)
    thread.start()


def _read_movies(definition_id: int, title_ids: list[int]) -> None:
    """A movie file of the recorded size is the file nexcrate knows, and its release name and media data stay. Another
    size is another file under the same name: it is read as "read the file again" does. Never raises."""
    from .disk import movie_file

    for title_id in title_ids:
        try:
            with SessionLocal() as db:
                rows = _rows(db, definition_id, [title_id])
                version = rows[0][0] if rows else None
                if version is None or not version.root_folder or not version.relative_path:
                    continue
                size = Path(version.root_folder, version.relative_path).stat().st_size
                if size == version.size:
                    continue
            movie_file.read_again(title_id, definition_id)
        except HTTPException, OSError:
            logger.info("Title %d: its file in the new folder could not be read again", title_id)
        except Exception:
            logger.exception("Title %d: reading its file in the new folder failed", title_id)


def wait_idle(timeout: float = 30.0) -> None:
    """For tests."""
    for thread in _threads:
        thread.join(timeout)
