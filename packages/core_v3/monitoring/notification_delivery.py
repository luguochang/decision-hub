"""独立邮箱/会话回读原件可补充送达事实，不重发或修改旧未知。"""

import re
from datetime import datetime
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Literal

from pydantic import Field

from packages.core_v3.monitoring.models import Digest, canonical, digest
from packages.core_v3.monitoring.notification_config import NotificationProfile
from packages.core_v3.monitoring.notification_facts import (
    append_fact,
    check_profile,
    read_facts,
    receipt_arm,
)
from packages.core_v3.monitoring.notification_models import (
    NotificationFact,
    NotificationIntent,
    NotificationModel,
)
from packages.core_v3.monitoring.persistence import connection, invalid, mismatch
from packages.core_v3.monitoring.records import ObservationReference
from packages.core_v3.research.artifacts import ArtifactStore

if TYPE_CHECKING:
    from packages.core_v3.monitoring.notification_receipts import TransportReceipt
    from packages.core_v3.monitoring.notification_storage import NotificationStore


class ChatReadback(NotificationModel):
    schema_version: Literal[1]
    kind: Literal["chat_readback"]
    chat_id: int = Field(strict=True)
    message_id: int = Field(gt=0, strict=True)
    date: int = Field(ge=0, strict=True)
    text: str
    observed_at: datetime


class DeliveryReceipt(NotificationModel):
    schema_version: Literal[1] = 1
    notification_id: str
    payload_sha256: Digest
    profile: NotificationProfile
    observed_at: datetime
    original: ObservationReference
    state: Literal["receiver_confirmed"] = "receiver_confirmed"


def _mailbox(
    intent: NotificationIntent,
    profile: NotificationProfile,
    raw: bytes,
    known_at: datetime,
    armed_at: datetime,
) -> None:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    if message.defects or message["Bcc"] is not None:
        raise mismatch("notification_mailbox_original_invalid")
    for name in ("Delivered-To", "To", "From", "Message-ID", "X-Decision-Hub-Payload-SHA256"):
        if len(message.get_all(name, [])) != 1:
            raise mismatch("notification_mailbox_identity_missing")
    recipient, sender = str(message["Delivered-To"]), str(message["From"])
    plain = message.get_body(preferencelist=("plain",))
    content = None if plain is None else plain.get_content()
    if (
        str(message["To"]) != recipient
        or digest({"destination": recipient, "sender": sender}) != profile.destination_sha256
        or str(message["Message-ID"]) != f"<{intent.notification_id}@decision-hub.local>"
        or str(message["X-Decision-Hub-Payload-SHA256"]) != intent.payload_sha256
        or not isinstance(content, str)
        or content.replace("\r\n", "\n").rstrip("\n") != intent.text.replace("\r\n", "\n")
    ):
        raise mismatch("notification_mailbox_body_mismatch")
    received = message.get_all("Received", [])
    if not received:
        raise mismatch("notification_mailbox_receipt_clock_missing")
    stamps = [parsedate_to_datetime(str(item).rsplit(";", 1)[-1].strip()) for item in received]
    if any(stamp.tzinfo is None or not armed_at <= stamp <= known_at for stamp in stamps):
        raise mismatch("notification_mailbox_receipt_clock_invalid")


def verify_delivery_original(
    artifacts: ArtifactStore,
    intent: NotificationIntent,
    profile: NotificationProfile,
    reference: ObservationReference,
    *,
    now: datetime,
) -> None:
    actual = artifacts.get_observation(reference.observation_id)
    if (
        actual is None
        or (actual.source_id, actual.content_sha256, actual.known_at)
        != (reference.source_id, reference.content_sha256, reference.known_at)
        or profile.target != intent.action.target
        or not intent.prepared_at <= reference.event_at <= reference.known_at <= now
    ):
        raise mismatch("notification_readback_identity_mismatch")
    raw = artifacts.read(reference.content_sha256)
    arm = receipt_arm(artifacts.db_path, intent, profile, reference, reference.event_at)
    prefix = f"{profile.profile_id}:{profile.revision}"
    if profile.channel == "email":
        if (
            actual.source_id != "notification:mailbox:" + prefix
            or actual.media_type != "message/rfc822"
            or not re.fullmatch(
                rf"mailbox://{re.escape(profile.profile_id)}/{profile.revision}/messages/[A-Za-z0-9_-]+",
                actual.source_uri,
            )
        ):
            raise mismatch("notification_mailbox_source_invalid")
        _mailbox(intent, profile, raw, reference.known_at, arm.observed_at)
    elif profile.channel == "telegram":
        value = ChatReadback.model_validate_json(raw)
        if (
            actual.source_id != "notification:chat:" + prefix
            or actual.media_type != "application/json"
            or actual.source_uri
            != f"telegram-chat://{profile.profile_id}/{profile.revision}/messages/{value.message_id}"
            or digest({"destination": str(value.chat_id), "sender": None})
            != profile.destination_sha256
            or value.text != intent.text
            or value.observed_at != reference.event_at
            or not int(arm.observed_at.timestamp())
            <= value.date
            <= int(value.observed_at.timestamp())
        ):
            raise mismatch("notification_chat_readback_mismatch")
    else:
        raise invalid("notification_independent_readback_channel_invalid")


def verify_delivery_receipt(
    artifacts: ArtifactStore, intent: NotificationIntent, reference: ObservationReference
) -> DeliveryReceipt:
    actual = artifacts.get_observation(reference.observation_id)
    if (
        actual is None
        or (actual.source_id, actual.content_sha256, actual.known_at)
        != (reference.source_id, reference.content_sha256, reference.known_at)
        or actual.source_id != "notification:delivery:" + intent.notification_id
        or actual.source_uri != "notification://" + intent.notification_id + "/delivery"
    ):
        raise mismatch("notification_delivery_original_mismatch")
    receipt = DeliveryReceipt.model_validate_json(artifacts.read(reference.content_sha256))
    receipt_arm(artifacts.db_path, intent, receipt.profile, reference, receipt.observed_at)
    if (
        receipt.notification_id != intent.notification_id
        or receipt.payload_sha256 != intent.payload_sha256
        or receipt.observed_at != reference.event_at
        or receipt.observed_at > reference.known_at
    ):
        raise mismatch("notification_delivery_binding_mismatch")
    verify_delivery_original(
        artifacts, intent, receipt.profile, receipt.original, now=receipt.observed_at
    )
    return receipt


def verify_notification_receipt(
    artifacts: ArtifactStore, intent: NotificationIntent, reference: ObservationReference
) -> "DeliveryReceipt | TransportReceipt":
    if reference.source_id.startswith("notification:delivery:"):
        return verify_delivery_receipt(artifacts, intent, reference)
    from packages.core_v3.monitoring.notification_receipts import verify_receipt

    return verify_receipt(artifacts, intent, reference)


def confirm_delivery(
    store: "NotificationStore",
    notification_id: str,
    profile: NotificationProfile,
    original: ObservationReference,
) -> NotificationFact:
    intent = store.get(notification_id)
    if intent is None:
        raise invalid("notification_intent_missing")
    profile = NotificationProfile.model_validate(
        profile.model_dump(mode="python", warnings="error")
    )
    facts, now = store.facts(notification_id), store.monitors.clock()
    check_profile(intent, profile, facts)
    if not any(fact.state == "armed" for fact in facts):
        raise invalid("notification_readback_without_send_intent")
    verify_delivery_original(store.monitors.artifacts, intent, profile, original, now=now)
    for fact in facts:
        if (
            fact.state == "receiver_confirmed"
            and fact.receipt is not None
            and fact.receipt.source_id.startswith("notification:delivery:")
        ):
            if (
                verify_delivery_receipt(store.monitors.artifacts, intent, fact.receipt).original
                == original
            ):
                return fact
    receipt = DeliveryReceipt(
        notification_id=notification_id,
        payload_sha256=intent.payload_sha256,
        profile=profile,
        observed_at=now,
        original=original,
    )
    observation = store.monitors.artifacts.put(
        canonical(receipt.model_dump(mode="json")).encode(),
        source_id="notification:delivery:" + notification_id,
        source_uri="notification://" + notification_id + "/delivery",
        known_at=now,
        media_type="application/json",
    )
    with connection(store.db_path, write=True) as db:
        if read_facts(db, notification_id) != facts:
            raise invalid("notification_delivery_cas_conflict")
        return append_fact(
            db,
            intent,
            "receiver_confirmed",
            now,
            profile=profile,
            owner=facts[-1].owner,
            receipt=ObservationReference.from_observation(observation, event_at=now),
        )
