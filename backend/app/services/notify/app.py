"""The nexcrate app on an iPhone or iPad, by Apple's push service.

Apple's key cannot ship in a public image, so a small relay holds it (``NEXCRATE_PUSH_RELAY``). The relay gets a sealed
ticket for the device and a message only that device can read; it never learns a title. Nothing is sent, and the relay
never asked, before an app signs its device up (``routers/v1_push.py``).

No tile of the interface: the app makes, changes and removes its own row (``devices.py``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from ...config import get_settings
from . import sealing
from .base import ChannelError, Notice, host_of, request, status_error

LABEL = "App"
#: In the columns of ``NotificationTarget``: ``token`` the relay's ticket, ``topic`` the device's public key,
#: ``username`` the name the app gave the device, ``chat_id`` the number of the API key it signs in with, ``thread_id``
#: the day the app last signed it up.
PARENT_FIELDS = ("token", "topic", "username", "chat_id", "thread_id", "language")
PARENT_REQUIRED = ("token", "topic", "username", "chat_id")
CHILD_FIELDS: tuple[str, ...] = ()
CHILD_REQUIRED: tuple[str, ...] = ()
FIELDS = PARENT_FIELDS
SECRETS = ("token",)
REQUIRES_CODE = False

TITLE_MAX = 120
SUBTITLE_MAX = 120
TEXT_MAX = 400


class DeviceGone(ChannelError):
    """The relay says the ticket or the device is gone: no try helps, the app brings a new ticket when it starts."""

    def __init__(self) -> None:
        super().__init__("notify_device_gone")


@dataclass(frozen=True)
class Config:
    ticket: str
    key: str


def build(values: dict[str, str]) -> Config:
    return Config(ticket=values.get("token", ""), key=values.get("topic", ""))


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def message(notice: Notice) -> dict[str, Any]:
    """What the device shows: the event above, what it is about below, the rest as text, and where a tap leads."""
    lines = [line.strip() for line in notice.body.split("\n") if line.strip()]
    subtitle = ""
    if lines and lines[0].startswith("**") and lines[0].endswith("**") and len(lines[0]) > 4:
        subtitle = lines.pop(0)
    text = (" · " if subtitle else "\n").join(lines)
    return {
        "type": notice.event or "test",
        "title": _cut(notice.title, TITLE_MAX),
        "subtitle": _cut(subtitle.replace("**", ""), SUBTITLE_MAX),
        "text": _cut(text.replace("**", ""), TEXT_MAX),
        **(notice.place or {}),
    }


async def check(config: Config) -> None:
    return None


async def send(config: Config, notice: Notice) -> None:
    relay = get_settings().push_relay
    plain = json.dumps(message(notice), ensure_ascii=False, separators=(",", ":")).encode()
    try:
        enc = sealing.seal(plain, config.key)
    except ValueError as exc:
        raise ChannelError("notify_too_large", host=host_of(relay)) from exc
    answer = await request("POST", f"{relay}/v1/send", json={"ticket": config.ticket, "enc": enc})
    if answer.status_code == 410:
        raise DeviceGone
    if not answer.is_success:
        raise status_error(answer.status_code, host_of(relay))
