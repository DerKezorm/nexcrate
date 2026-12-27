"""Notifications to the owner's own services.

Every channel is a module with ``LABEL``, its fields per level (``PARENT_FIELDS``, ``CHILD_FIELDS``), which are
required and which are secrets, ``build(values)``, ``check(config)`` and ``send(config, notice)``. Another service
costs one module and a line below: targets, outbox and routes stay as they are.
"""

from __future__ import annotations

from types import ModuleType
from typing import Any

from . import app, apprise, discord, email, gotify, ntfy, telegram, webhook
from .base import DEFAULT_LEVEL, LEVELS, ChannelError, Notice

__all__ = ["CHANNELS", "DEFAULT_LEVEL", "LEVELS", "ChannelError", "Notice"]

#: In the order of the tabs.
CHANNELS: dict[str, ModuleType] = {
    "ntfy": ntfy,
    "gotify": gotify,
    "telegram": telegram,
    "discord": discord,
    "webhook": webhook,
    "apprise": apprise,
    "email": email,
}

#: Every channel the outbox sends through. The app's devices are no tiles, so its channel has no tab.
_MODULES: dict[str, ModuleType] = {**CHANNELS, "app": app}


def module(kind: str) -> ModuleType:
    return _MODULES[kind]


def label(kind: str) -> str:
    return str(_MODULES[kind].LABEL)


def fields(kind: str) -> tuple[str, ...]:
    return tuple(_MODULES[kind].FIELDS)


def parent_fields(kind: str) -> tuple[str, ...]:
    return tuple(_MODULES[kind].PARENT_FIELDS)


def child_fields(kind: str) -> tuple[str, ...]:
    return tuple(_MODULES[kind].CHILD_FIELDS)


def has_children(kind: str) -> bool:
    return bool(_MODULES[kind].CHILD_FIELDS)


def required(kind: str, child: bool) -> tuple[str, ...]:
    return tuple(_MODULES[kind].CHILD_REQUIRED if child else _MODULES[kind].PARENT_REQUIRED)


def secrets_of(kind: str) -> tuple[str, ...]:
    return tuple(_MODULES[kind].SECRETS)


def requires_code(kind: str) -> bool:
    return bool(_MODULES[kind].REQUIRES_CODE)


def can_list_chats(kind: str) -> bool:
    return hasattr(_MODULES[kind], "chats")


def build(kind: str, values: dict[str, str]) -> Any:
    return _MODULES[kind].build(values)


def fingerprint(kind: str, values: dict[str, str]) -> tuple[str, ...]:
    """A print of the connection: a test proves one address, and exactly that one may be saved afterwards."""
    return tuple(str(values.get(name, "")) for name in fields(kind))


async def check(kind: str, config: Any) -> dict[str, str] | None:
    return await _MODULES[kind].check(config)


async def chats(kind: str, config: Any) -> list[dict[str, str]]:
    return await _MODULES[kind].chats(config)


async def send(kind: str, config: Any, notice: Notice) -> None:
    await _MODULES[kind].send(config, notice)
