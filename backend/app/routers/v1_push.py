"""``/api/v1/push``: the nexcrate app signs a device up for notifications and chooses what it gets.

A device gets nothing the key could not read anyway, so the scope ``read`` is enough. The six rules of ``v1.py`` hold;
errors are flat.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import BaseModel, Field

from ..db import SessionLocal
from ..deps import DbSession, require_scope
from ..meldungen import error, v1_error_responses
from ..models import ApiKey, NotificationTarget
from ..services import notify
from ..services.notify import app as app_channel
from ..services.notify import devices, sealing, targets, texts
from ..services.notify.base import ChannelError, Notice

router = APIRouter(prefix="/api/v1", tags=["v1"], dependencies=[Depends(require_scope("read"))])

ReadKey = Annotated[ApiKey, Depends(require_scope("read"))]
Device = Annotated[
    str,
    Path(pattern=r"^[A-Za-z0-9-]{16,64}$", description="A random name the app made for this device and keeps."),
]
Language = Annotated[str, Query(max_length=35, description="The language of the words, de or en; any other means en.")]


class KindOut(BaseModel):
    id: str
    title: str
    hint: str
    on: bool


class GroupOut(BaseModel):
    id: str
    title: str
    kinds: list[KindOut]


class PushOut(BaseModel):
    on: bool = Field(description="Whether this device is signed up.")
    groups: list[GroupOut] = Field(description="Every kind of notification, and whether this device wants it.")


class SignUpIn(BaseModel):
    ticket: str = Field(min_length=1, max_length=2000, description="From the relay, for this device.")
    key: str = Field(max_length=100, description="The device's public X25519 key, base64.")
    language: str = Field(default="en", max_length=35)
    name: str = Field(default="", max_length=100, description="What the owner calls the device.")


class KindsIn(BaseModel):
    kinds: dict[str, bool] = Field(max_length=100)


_UNKNOWN = (404, "push_device_unknown")
_OFF = (409, "push_off")


def _language(value: str) -> str:
    return "de" if value.lower().split("-")[0].split("_")[0] == "de" else "en"


def _here(db: DbSession, key: ApiKey, device: str) -> NotificationTarget:
    target = devices.find(db, key, device)
    if target is None or not devices.signed_up(target):
        raise error("push_device_unknown", "This device is not signed up for notifications.", 404)
    return target


@router.get(
    "/push/{device}",
    response_model=PushOut,
    summary="What a device gets notifications about",
    description="Also for a device that never signed up: then `on` is false and the kinds show the defaults. "
    "Since 1.13.0, where `capabilities.push` is true.",
)
def show(device: Device, key: ReadKey, db: DbSession, language: Language = "en") -> PushOut:
    return PushOut.model_validate(devices.state(devices.find(db, key, device), _language(language)))


@router.put(
    "/push/{device}",
    response_model=PushOut,
    summary="Sign a device up for notifications",
    description="With the ticket of the relay and the public key of the device. Repeat it at every start, tickets "
    "change; the choice stays. What was going on before is not sent.",
    responses=v1_error_responses((422, "push_ticket_invalid"), (422, "invalid_input"), _OFF),
)
def sign_up(device: Device, payload: SignUpIn, key: ReadKey, db: DbSession) -> PushOut:
    if not devices.available():
        raise error("push_off", "This nexcrate sends no notifications to the app.", 409)
    if not sealing.key_valid(payload.key):
        raise error("push_ticket_invalid", "The public key of the device is not usable.", 422)
    language = _language(payload.language)
    target = devices.sign_up(
        db, key, device, ticket=payload.ticket, public_key=payload.key, name=payload.name, language=language
    )
    return PushOut.model_validate(devices.state(target, language))


@router.put(
    "/push/{device}/kinds",
    response_model=PushOut,
    summary="Choose what a device gets",
    description="Only the kinds named change. A kind nexcrate does not know changes nothing at all.",
    responses=v1_error_responses(_UNKNOWN, (422, "push_kind_unknown")),
)
def choose(device: Device, payload: KindsIn, key: ReadKey, db: DbSession) -> PushOut:
    target = _here(db, key, device)
    for kind in payload.kinds:
        if kind not in texts.EVENT_KEYS:
            raise error("push_kind_unknown", "nexcrate does not know this kind of notification.", 422, kind=kind[:40])
    devices.choose(db, target, payload.kinds)
    return PushOut.model_validate(devices.state(target, _language(target.language)))


@router.post(
    "/push/{device}/test",
    status_code=204,
    summary="Send a test notification to a device",
    description="At once, not through the queue: 204 means the relay took it for Apple.",
    responses=v1_error_responses(_UNKNOWN, (502, "push_relay_failed")),
)
async def test(device: Device, key: ReadKey) -> Response:
    with SessionLocal() as db:
        target = _here(db, key, device)
        target_id, language = target.id, _language(target.language)
        config = notify.build(devices.CHANNEL, targets.values(db, target))
    try:
        await notify.send(devices.CHANNEL, config, Notice(title="nexcrate", body=texts.word("app_test", language)))
    except app_channel.DeviceGone:
        with SessionLocal() as db:
            gone = db.get(NotificationTarget, target_id)
            if gone is not None:
                devices.sign_off(db, gone)
                db.commit()
        raise error("push_device_unknown", "This device is not signed up for notifications.", 404) from None
    except ChannelError as exc:
        raise error("push_relay_failed", "The notification could not be sent.", 502, reason=exc.code) from exc
    return Response(status_code=204)


@router.delete(
    "/push/{device}",
    status_code=204,
    summary="No more notifications for a device",
    description="nexcrate forgets the ticket and the key. The choice stays for the next time the device signs up.",
)
def sign_off(device: Device, key: ReadKey, db: DbSession) -> Response:
    target = devices.find(db, key, device)
    if target is not None:
        devices.sign_off(db, target)
        db.commit()
    return Response(status_code=204)
