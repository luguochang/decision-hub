"""应答原件不含认证wire；正面结论必须从同一业务ACK重新推导。"""

import base64
import hashlib
import json
from datetime import datetime
from typing import Literal

from pydantic import Field

from packages.core_v3.monitoring.models import Digest, canonical, digest
from packages.core_v3.monitoring.notification_channels import (
    ChannelReply,
    ClassifiedReply,
    WebhookAck,
    classify_reply,
    response_digest,
)
from packages.core_v3.monitoring.notification_config import NotificationProfile
from packages.core_v3.monitoring.notification_facts import receipt_arm
from packages.core_v3.monitoring.notification_models import NotificationIntent, NotificationModel
from packages.core_v3.monitoring.persistence import mismatch
from packages.core_v3.monitoring.records import ObservationReference
from packages.core_v3.research.artifacts import ArtifactStore


class TransportReceipt(NotificationModel):
    schema_version: Literal[1] = 1
    notification_id: str
    payload_sha256: Digest
    profile: NotificationProfile
    observed_at: datetime
    status: int | None = Field(default=None, strict=True)
    smtp_code: int | None = Field(default=None, strict=True)
    error: Literal["transport_error", "send_rejected"] | None
    original_body_sha256: Digest
    original_byte_length: int = Field(ge=0, strict=True)
    full_original_retained: bool = Field(strict=True)
    safe_response_body_b64: str | None
    state: Literal["transport_accepted", "receiver_confirmed", "failed", "unknown"]
    reason: str | None


def archive_reply(
    artifacts: ArtifactStore,
    intent: NotificationIntent,
    profile: NotificationProfile,
    reply: ChannelReply,
    *,
    now: datetime,
    destination: str,
    secrets: tuple[str, ...],
) -> tuple[ClassifiedReply, ObservationReference]:
    if not intent.prepared_at <= reply.observed_at <= now:
        raise mismatch("notification_reply_clock_invalid")
    result = classify_reply(profile, intent, reply, destination=destination, secrets=secrets)
    body = TransportReceipt(
        notification_id=intent.notification_id,
        payload_sha256=intent.payload_sha256,
        profile=profile,
        observed_at=reply.observed_at,
        status=reply.status,
        smtp_code=reply.smtp_code,
        error=reply.error,
        original_body_sha256=response_digest(reply),
        original_byte_length=len(reply.body),
        full_original_retained=result.safe_original is not None
        and result.safe_original == reply.body,
        safe_response_body_b64=None
        if result.safe_original is None
        else base64.b64encode(result.safe_original).decode("ascii"),
        state=result.state,
        reason=result.reason,
    )
    observation = artifacts.put(
        canonical(body.model_dump(mode="json")).encode(),
        source_id="notification:transport:" + intent.notification_id,
        source_uri="notification://" + intent.notification_id + "/transport",
        known_at=now,
        media_type="application/json",
    )
    return result, ObservationReference.from_observation(observation, event_at=reply.observed_at)


def verify_receipt(
    artifacts: ArtifactStore, intent: NotificationIntent, reference: ObservationReference
) -> TransportReceipt:
    actual = artifacts.get_observation(reference.observation_id)
    if actual is None or (actual.content_sha256, actual.source_id, actual.known_at) != (
        reference.content_sha256,
        reference.source_id,
        reference.known_at,
    ):
        raise mismatch("notification_receipt_original_mismatch")
    if (
        actual.source_id != "notification:transport:" + intent.notification_id
        or actual.source_uri != "notification://" + intent.notification_id + "/transport"
    ):
        raise mismatch("notification_receipt_source_mismatch")
    receipt = TransportReceipt.model_validate_json(artifacts.read(reference.content_sha256))
    arm = receipt_arm(artifacts.db_path, intent, receipt.profile, reference, receipt.observed_at)
    if (
        receipt.notification_id != intent.notification_id
        or receipt.payload_sha256 != intent.payload_sha256
        or receipt.profile.target != intent.action.target
        or receipt.observed_at != reference.event_at
    ):
        raise mismatch("notification_receipt_binding_mismatch")
    if receipt.state in ("transport_accepted", "receiver_confirmed"):
        raw = base64.b64decode(receipt.safe_response_body_b64 or "", validate=True)
        if receipt.profile.channel != "email" and (
            not receipt.full_original_retained
            or len(raw) != receipt.original_byte_length
            or hashlib.sha256(raw).hexdigest() != receipt.original_body_sha256
        ):
            raise mismatch("notification_receipt_body_sha_mismatch")
        destination = None
        if (
            receipt.profile.channel == "webhook"
            and WebhookAck.model_validate_json(raw).received_at < arm.observed_at
        ):
            raise mismatch("notification_application_ack_before_armed")
        if receipt.profile.channel == "telegram":
            destination = str(json.loads(raw)["result"]["chat"]["id"])
            if json.loads(raw)["result"]["date"] < int(arm.observed_at.timestamp()):
                raise mismatch("notification_telegram_ack_before_armed")
            if (
                digest({"destination": destination, "sender": None})
                != receipt.profile.destination_sha256
            ):
                raise mismatch("notification_telegram_destination_mismatch")
        reply = ChannelReply(
            receipt.observed_at, receipt.status, raw, receipt.smtp_code, receipt.error
        )
        result = classify_reply(receipt.profile, intent, reply, destination=destination)
        if result.state != receipt.state:
            raise mismatch("notification_receipt_not_accepted")
    return receipt
