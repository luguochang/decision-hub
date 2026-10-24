"""只解释可绑定的应答；HTTP状态和SMTP提交不冒充实际收件。"""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from pydantic import ConfigDict, TypeAdapter, field_validator

from packages.core_v3.monitoring.models import Digest, MonitorModel, canonical, uuid_text
from packages.core_v3.monitoring.notification_config import NotificationProfile
from packages.core_v3.monitoring.notification_models import NotificationIntent
from packages.core_v3.research.state_machine import JsonValue

JSON = TypeAdapter(dict[str, JsonValue], config=ConfigDict(strict=True, allow_inf_nan=False))


@dataclass(frozen=True, repr=False)
class ChannelReply:
    observed_at: datetime
    status: int | None = None
    body: bytes = b""
    smtp_code: int | None = None
    error: Literal["transport_error", "send_rejected"] | None = None


@dataclass(frozen=True)
class ClassifiedReply:
    state: Literal["transport_accepted", "receiver_confirmed", "failed", "unknown"]
    safe_original: bytes | None
    reason: str | None


class WebhookAck(MonitorModel):
    schema_version: Literal[1]
    notification_id: str
    payload_sha256: Digest
    received: Literal[True]
    received_at: datetime
    receipt_id: str

    @field_validator("notification_id", "receipt_id")
    @classmethod
    def actual_uuid(cls, value: str) -> str:
        return uuid_text(value)

    @field_validator("received", mode="before")
    @classmethod
    def exact_true(cls, value: object) -> Literal[True]:
        if type(value) is not bool or value is not True:
            raise ValueError("应用ACK必须是精确布尔true。")
        return True

    @field_validator("received_at")
    @classmethod
    def received_clock(cls, value: datetime) -> datetime:
        return cls.utc_clock(value)


def _credential_echo(value: JsonValue, secrets: tuple[str, ...]) -> bool:
    if isinstance(value, str):
        return any(secret in value for secret in secrets if secret)
    if isinstance(value, list):
        return any(_credential_echo(item, secrets) for item in value)
    if isinstance(value, dict):
        return any(
            _credential_echo(key, secrets) or _credential_echo(item, secrets)
            for key, item in value.items()
        )
    return False


def _unique_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("notification_response_duplicate_json_key")
        result[key] = value
    return result


def _response_object(raw: bytes) -> dict[str, JsonValue]:
    value: object = json.loads(raw, object_pairs_hook=_unique_members)
    return JSON.validate_python(value)


def _webhook(
    profile: NotificationProfile, intent: NotificationIntent, reply: ChannelReply
) -> ClassifiedReply:
    if profile.ack_contract != "notification_ack_v1":
        return ClassifiedReply("unknown", None, "application_ack_not_configured")
    ack = WebhookAck.model_validate_json(reply.body)
    if (
        ack.notification_id != intent.notification_id
        or ack.payload_sha256 != intent.payload_sha256
        or not intent.prepared_at <= ack.received_at <= reply.observed_at
    ):
        return ClassifiedReply("unknown", None, "application_ack_mismatch")
    return ClassifiedReply("receiver_confirmed", reply.body, None)


def _telegram(
    intent: NotificationIntent, reply: ChannelReply, destination: str | None
) -> ClassifiedReply:
    value = JSON.validate_json(reply.body)
    result = value.get("result")
    if (
        type(value.get("ok")) is not bool
        or value.get("ok") is not True
        or not isinstance(result, dict)
    ):
        return ClassifiedReply("unknown", None, "telegram_ack_missing")
    chat, message_id, stamp = result.get("chat"), result.get("message_id"), result.get("date")
    if (
        not isinstance(chat, dict)
        or type(chat.get("id")) is not int
        or str(chat["id"]) != destination
        or type(message_id) is not int
        or message_id <= 0
        or type(stamp) is not int
        or stamp < 0
        or stamp < int(intent.prepared_at.timestamp())
        or result.get("text") != intent.text
        or datetime.fromtimestamp(stamp, UTC) > reply.observed_at
    ):
        return ClassifiedReply("unknown", None, "telegram_ack_mismatch")
    return ClassifiedReply("transport_accepted", reply.body, None)


def classify_reply(
    profile: NotificationProfile,
    intent: NotificationIntent,
    reply: ChannelReply,
    *,
    destination: str | None = None,
    secrets: tuple[str, ...] = (),
) -> ClassifiedReply:
    if reply.error is not None:
        return ClassifiedReply(
            "unknown" if reply.error == "transport_error" else "failed", None, reply.error
        )
    if any(value.encode() in reply.body for value in secrets if value):
        return ClassifiedReply("unknown", None, "credential_echo_rejected")
    if profile.channel == "email":
        if type(reply.smtp_code) is int and reply.smtp_code == 250:
            body = canonical(
                {"smtp_code": 250, "message_id": f"<{intent.notification_id}@decision-hub.local>"}
            ).encode()
            return ClassifiedReply("transport_accepted", body, None)
        return ClassifiedReply("failed", None, "smtp_not_accepted")
    if type(reply.status) is not int or not 200 <= reply.status < 300:
        return ClassifiedReply(
            "failed" if reply.status is not None and 400 <= reply.status < 500 else "unknown",
            None,
            "http_not_accepted",
        )
    try:
        if _credential_echo(_response_object(reply.body), secrets):
            return ClassifiedReply("unknown", None, "credential_echo_rejected")
        return (
            _webhook(profile, intent, reply)
            if profile.channel == "webhook"
            else _telegram(intent, reply, destination)
        )
    except (ValueError, TypeError, OverflowError, RecursionError):
        return ClassifiedReply("unknown", None, "invalid_channel_ack")


def response_digest(reply: ChannelReply) -> str:
    return hashlib.sha256(reply.body).hexdigest()
