"""The folder the owner chose by hand for one version of one title (issue 30).

It comes before the library rules and the default folder (``folder_rules.folder_for``) and holds until the owner
chooses another one or goes back to automatic. Stored in ``settings`` as ``own_folder:<version id>``, not as a column:
a new column would cost the copy of the database before the schema change when updating. Version ids are never used
twice, so a row a removed version leaves behind means nothing; ``sweep`` takes it away.
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session as OrmSession

from ..db import get_setting, set_setting
from ..models import Setting, Version

PREFIX = "own_folder:"


def _key(version_id: int) -> str:
    return f"{PREFIX}{version_id}"


def of(db: OrmSession, version_id: int) -> str | None:
    """The folder chosen by hand for this version, or None while it is chosen automatically."""
    return get_setting(db, _key(version_id), "") or None


def choose(db: OrmSession, version_id: int, folder: str) -> None:
    """Stage the choice; the caller commits."""
    set_setting(db, _key(version_id), folder)


def forget(db: OrmSession, version_id: int) -> None:
    """Back to automatic; the caller commits."""
    row = db.get(Setting, _key(version_id))
    if row is not None:
        db.delete(row)


def follow(db: OrmSession, version: Version) -> None:
    """The owner said on the page "Folders" that a version lies elsewhere: a choice by hand goes with it."""
    if version.root_folder and of(db, version.id) is not None:
        choose(db, version.id, version.root_folder)


def sweep(db: OrmSession) -> None:
    """Remove the choices of versions that are gone; the caller commits."""
    keys = set(db.scalars(select(Setting.key).where(Setting.key.startswith(PREFIX, autoescape=True))))
    if not keys:
        return
    alive = {_key(version_id) for version_id in db.scalars(select(Version.id))}
    gone = sorted(keys - alive)
    for start in range(0, len(gone), 500):
        db.execute(delete(Setting).where(Setting.key.in_(gone[start : start + 500])))
