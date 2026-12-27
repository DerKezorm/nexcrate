"""The devices of the nexcrate app: sign up, choose, sign off.

A device is not a key: an iPhone and an iPad share one key through iCloud, so the app names each device itself. What a
device wants is its own choice and stays when it signs off or its ticket is gone, for the next time it signs up.
Revoking the key takes its devices with it.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session as OrmSession

from ... import crypto
from ...config import get_settings
from ...models import ApiKey, NotificationMessage, NotificationTarget, utcnow
from ..schreibweisen import nfc
from . import outbox, texts
from .base import DEFAULT_LEVEL

CHANNEL = "app"
#: More than a household has; the one that signed up longest ago goes first.
DEVICES_MAX = 20
#: What a device gets that never chose: a title is there, a download waits for the owner, nexcrate is in trouble.
DEFAULTS = ("download_imported", "problem_opened", "health_changed")

#: The words of the app's settings, per event: its name and what it means.
KINDS: dict[str, dict[str, tuple[str, str]]] = {
    "de": {
        "download_started": ("Download gestartet", "nexcrate hat etwas gefunden und lädt es."),
        "download_imported": ("Neu in der Bibliothek", "Ein Film, eine Folge oder ein Album liegt bereit."),
        "download_upgraded": ("Verbessert", "Eine Datei wurde durch eine bessere ersetzt."),
        "download_failed": ("Download fehlgeschlagen", "nexcrate sucht von selbst ein anderes Release."),
        "problem_opened": ("Ein Download braucht dich", "Es hängt etwas, das nexcrate nicht allein lösen kann."),
        "title_added": ("Titel hinzugefügt", "Auch die, die ein anderes Programm hinzufügt."),
        "title_removed": ("Titel entfernt", "Ein Titel ist nicht mehr in der Bibliothek."),
        "file_deleted": ("Datei gelöscht", "Eine Datei ist aus einem Ordner verschwunden."),
        "season_complete": ("Staffel vollständig", "Die letzte fehlende Folge einer Staffel ist da."),
        "request_made": ("Neue Anfrage", "Ein anderes Programm wünscht sich einen Titel."),
        "health_changed": ("Störung", "Etwas stimmt nicht, oder es ist wieder in Ordnung."),
        "update_available": ("Neue nexcrate-Version", "Einmal je Version."),
    },
    "en": {
        "download_started": ("Download started", "nexcrate found something and is loading it."),
        "download_imported": ("New in the library", "A movie, an episode or an album is ready."),
        "download_upgraded": ("Upgraded", "A file was replaced by a better one."),
        "download_failed": ("Download failed", "nexcrate looks for another release by itself."),
        "problem_opened": ("A download needs you", "Something is stuck that nexcrate cannot solve alone."),
        "title_added": ("Title added", "Also those another program adds."),
        "title_removed": ("Title removed", "A title is no longer in the library."),
        "file_deleted": ("File deleted", "A file is gone from a folder."),
        "season_complete": ("Season complete", "The last missing episode of a season is there."),
        "request_made": ("New request", "Another program wants a title."),
        "health_changed": ("Trouble", "Something is wrong, or fine again."),
        "update_available": ("New nexcrate version", "Once per version."),
    },
}
GROUPS: dict[str, dict[str, str]] = {
    "de": {"loading": "Laden", "attention": "Braucht dich", "library": "Bibliothek", "operation": "Betrieb"},
    "en": {"loading": "Loading", "attention": "Needs you", "library": "Library", "operation": "Operation"},
}


def available() -> bool:
    """Whether this nexcrate sends to the app at all; an empty relay address switches it off."""
    return bool(get_settings().push_relay)


def find(db: OrmSession, key: ApiKey, device: str) -> NotificationTarget | None:
    return db.scalar(
        select(NotificationTarget).where(
            NotificationTarget.channel == CHANNEL,
            NotificationTarget.username == device,
            NotificationTarget.chat_id == str(key.id),
        )
    )


def signed_up(target: NotificationTarget | None) -> bool:
    return target is not None and target.enabled and bool(target.token)


def owned(db: OrmSession, target: NotificationTarget) -> bool:
    """The key the device signs in with still exists."""
    return target.chat_id.isdigit() and db.get(ApiKey, int(target.chat_id)) is not None


def state(target: NotificationTarget | None, language: str) -> dict[str, Any]:
    """The page of the app's settings: every kind in its group, in the device's words, on or off here."""
    chosen = set(target.events or {}) if target is not None else set(DEFAULTS)
    return {
        "on": signed_up(target),
        "groups": [
            {
                "id": group,
                "title": GROUPS[language][group],
                "kinds": [
                    {"id": key, "title": KINDS[language][key][0], "hint": KINDS[language][key][1], "on": key in chosen}
                    for key in keys
                ],
            }
            for group, keys in texts.GROUPS
        ],
    }


def sign_off(db: OrmSession, target: NotificationTarget) -> None:
    """Forget ticket and key and what still waits; the choice stays. Does not commit."""
    target.enabled = False
    target.token = ""
    target.topic = ""
    db.execute(
        delete(NotificationMessage).where(
            NotificationMessage.target_id == target.id, NotificationMessage.state == "pending"
        )
    )


def sign_up(db: OrmSession, key: ApiKey, device: str, *, ticket: str, public_key: str, name: str,
            language: str) -> NotificationTarget:  # fmt: skip
    """Sign a device up, or renew it: tickets change, so the app does this at every start. Commits."""
    everyone = list(db.scalars(select(NotificationTarget).where(NotificationTarget.channel == CHANNEL)))
    # A ticket reaches one device: whoever had it under another name or key would get everything twice.
    for other in everyone:
        same = other.username == device and other.chat_id == str(key.id)
        if not same and other.token and crypto.decrypt(other.token) == ticket:
            sign_off(db, other)
    target = find(db, key, device)
    if target is None:
        own = sorted((row for row in everyone if row.chat_id == str(key.id)), key=lambda row: (row.thread_id, row.id))
        for row in own[: max(0, len(own) - DEVICES_MAX + 1)]:
            db.delete(row)
        target = NotificationTarget(
            channel=CHANNEL,
            name="",
            username=device,
            chat_id=str(key.id),
            verified=True,
            enabled=False,
            events=dict.fromkeys(DEFAULTS, DEFAULT_LEVEL),
        )
        db.add(target)
    if not signed_up(target):
        outbox.start_at_newest(db, target)
    target.enabled = True
    target.token = crypto.encrypt(ticket)
    target.topic = public_key
    target.name = nfc(name.strip())[:100] or "iPhone"
    target.language = language
    target.thread_id = utcnow().date().isoformat()
    db.commit()
    return target


def choose(db: OrmSession, target: NotificationTarget, kinds: dict[str, bool]) -> None:
    """Switch kinds on or off on this device. Commits."""
    events = dict(target.events or {})
    for kind, on in kinds.items():
        if on:
            events.setdefault(kind, DEFAULT_LEVEL)
        else:
            events.pop(kind, None)
    target.events = events
    db.commit()


def forget_key(db: OrmSession, key_id: int) -> None:
    """The key is revoked: its devices go with it. Does not commit."""
    for target in db.scalars(
        select(NotificationTarget).where(
            NotificationTarget.channel == CHANNEL, NotificationTarget.chat_id == str(key_id)
        )
    ):
        db.delete(target)
