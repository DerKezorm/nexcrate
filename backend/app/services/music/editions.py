"""Which edition of an album the owner wants, said once (24.12.2026, issue #29).

* ``edition``: the target rule (``target.choose``), ``standard`` or ``most_tracks``.
* ``keep_owned``: an album whose files fit a release completely is done with it (``target_follow.moves``); off, the
  download asks when the target has songs the release lacks.

A music library from before the settings came keeps what it did (``most_tracks``, asking) until its owner changes it.
A new one starts with the standard edition and keeps what is complete; ``store.ensure_definition`` writes that down
when the first music comes in.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ...db import get_setting, set_setting
from ...models import VersionDefinition
from . import target

SETTING_EDITION = "music_target_edition"
SETTING_KEEP = "music_target_keep_owned"


def _from_before(db: OrmSession) -> bool:
    return db.scalar(select(VersionDefinition.id).where(VersionDefinition.kind == "album").limit(1)) is not None


def edition(db: OrmSession) -> str:
    stored = get_setting(db, SETTING_EDITION)
    if stored in target.EDITIONS:
        return stored
    return target.MOST_TRACKS if _from_before(db) else target.STANDARD


def keep_owned(db: OrmSession) -> bool:
    stored = get_setting(db, SETTING_KEEP)
    return stored == "1" if stored else not _from_before(db)


def store_choice(db: OrmSession, edition_: str, keep: bool) -> None:
    """Stage both settings; the caller commits."""
    if edition_ not in target.EDITIONS:
        raise ValueError(edition_)
    set_setting(db, SETTING_EDITION, edition_)
    set_setting(db, SETTING_KEEP, "1" if keep else "0")


def settle_new(db: OrmSession) -> None:
    """The first music of this nexcrate: what holds for a new library is written down, unless it was chosen before."""
    store_choice(db, edition(db), keep_owned(db))
