import json
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import SecretStr

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.notification_channels import ChannelReply
from packages.core_v3.monitoring.notification_config import (
    NotificationProfile,
    ResolvedTarget,
    SmtpSettings,
)
from packages.core_v3.monitoring.notification_delivery import confirm_delivery
from packages.core_v3.monitoring.notification_models import NotificationIntent
from packages.core_v3.monitoring.notification_receipts import archive_reply
from packages.core_v3.monitoring.notification_recovery import recover_all
from packages.core_v3.monitoring.notification_smtp import email_message
from packages.core_v3.monitoring.notification_storage import NotificationStore
from packages.core_v3.monitoring.records import ObservationReference

from .test_checks import NOW
from .test_notification_support import notification_environment
from .test_notifier import runtime


def test_recovery_rejects_matching_ack_archived_before_actual_armed_fact(tmp_path: Path) -> None:
    store, action_id, profile, target = runtime(tmp_path)
    intent = store.prepare(action_id)
    early = NOW + timedelta(seconds=6)
    body = {
        "schema_version": 1,
        "notification_id": intent.notification_id,
        "payload_sha256": intent.payload_sha256,
        "received": True,
        "received_at": early.isoformat(),
        "receipt_id": str(uuid4()),
    }
    archive_reply(
        store.monitors.artifacts,
        intent,
        profile,
        ChannelReply(early, status=200, body=json.dumps(body).encode()),
        now=early,
        destination=target.destination.get_secret_value(),
        secrets=(),
    )
    store.monitors.clock = lambda: NOW + timedelta(seconds=10)
    store.arm(intent, profile, str(uuid4()))
    store.monitors.clock = lambda: NOW + timedelta(seconds=11)
    with pytest.raises(CoreError):
        recover_all(store, 64)
    assert store.delivered(intent.notification_id) is False
    assert store.monitors.action_events(action_id)[-1].state == "armed"


def premature_readback(
    intent: NotificationIntent, target: ResolvedTarget, channel: str
) -> tuple[bytes, str, str, str]:
    if channel == "telegram":
        raw = json.dumps(
            {
                "schema_version": 1,
                "kind": "chat_readback",
                "chat_id": -1234,
                "message_id": 17,
                "date": int((NOW + timedelta(seconds=6)).timestamp()),
                "text": intent.text,
                "observed_at": (NOW + timedelta(seconds=12)).isoformat(),
            }
        ).encode()
        return (
            raw,
            "notification:chat:explicit:1",
            "telegram-chat://explicit/1/messages/17",
            "application/json",
        )
    raw = (
        b"Delivered-To: to@example.test\r\n"
        b"Received: from relay by mailbox; Thu, 1 Jan 2026 00:00:06 +0000\r\n"
        + email_message(intent, target)
    )
    return (
        raw,
        "notification:mailbox:explicit:1",
        "mailbox://explicit/1/messages/inbox17",
        "message/rfc822",
    )


@pytest.mark.parametrize("channel", ["telegram", "email"])
def test_independent_readback_original_event_cannot_predate_actual_armed(
    tmp_path: Path, channel: str
) -> None:
    monitors, action = notification_environment(tmp_path, channel)
    store = NotificationStore(monitors)
    intent = store.prepare(action)
    target = (
        ResolvedTarget(SecretStr("-1234"))
        if channel == "telegram"
        else ResolvedTarget(SecretStr("to@example.test"), sender=SecretStr("from@example.test"))
    )
    smtp = (
        SmtpSettings(host="smtp.example.test", port=465, tls="ssl", sender_reference="FROM")
        if channel == "email"
        else None
    )
    profile = NotificationProfile.model_validate(
        {
            "profile_id": "explicit",
            "revision": 1,
            "channel": channel,
            "destination_reference": "DEST",
            "destination_sha256": target.destination_sha256,
            "smtp": smtp,
        }
    )
    monitors.clock = lambda: NOW + timedelta(seconds=10)
    store.arm(intent, profile, str(uuid4()))
    monitors.clock = lambda: NOW + timedelta(seconds=12)
    raw, source, uri, media = premature_readback(intent, target, channel)
    original = monitors.artifacts.put(
        raw, source_id=source, source_uri=uri, known_at=monitors.clock(), media_type=media
    )
    with pytest.raises(CoreError):
        confirm_delivery(
            store,
            intent.notification_id,
            profile,
            ObservationReference.from_observation(original, event_at=original.known_at),
        )
    assert store.delivered(intent.notification_id) is False
