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
from packages.core_v3.monitoring.notification_smtp import email_message
from packages.core_v3.monitoring.notification_storage import NotificationStore
from packages.core_v3.monitoring.notifier import Notifier
from packages.core_v3.monitoring.records import ObservationReference

from .test_checks import NOW
from .test_notification_support import notification_environment
from .test_notifier import Receiver


def chat_readback(intent: NotificationIntent) -> bytes:
    return json.dumps(
        {
            "schema_version": 1,
            "kind": "chat_readback",
            "chat_id": -1234,
            "message_id": 17,
            "date": int((NOW + timedelta(seconds=6)).timestamp()),
            "text": intent.text,
            "observed_at": (NOW + timedelta(seconds=8)).isoformat(),
        }
    ).encode()


def telegram_profile(target: ResolvedTarget) -> NotificationProfile:
    return NotificationProfile(
        profile_id="explicit",
        revision=1,
        channel="telegram",
        destination_reference="CHAT",
        destination_sha256=target.destination_sha256,
        credential_reference="BOT",
    )


def test_mailbox_original_confirms_delivery_but_smtp250_and_outgoing_copy_do_not(
    tmp_path: Path,
) -> None:
    monitors, action_id = notification_environment(tmp_path, "email")
    store = NotificationStore(monitors)
    intent = store.prepare(action_id)
    target = ResolvedTarget(SecretStr("to@example.test"), sender=SecretStr("from@example.test"))
    profile = NotificationProfile(
        profile_id="explicit",
        revision=1,
        channel="email",
        destination_reference="TO",
        destination_sha256=target.destination_sha256,
        smtp=SmtpSettings(host="smtp.example.test", port=465, tls="ssl", sender_reference="FROM"),
    )
    store.arm(intent, profile, str(uuid4()))
    monitors.clock = lambda: NOW + timedelta(seconds=8)
    fact = store.record_reply(
        intent,
        profile,
        ChannelReply(NOW + timedelta(seconds=6), smtp_code=250),
        destination=target.destination.get_secret_value(),
    )
    store.settle(intent, fact)
    assert store.delivered(intent.notification_id) is False
    outgoing = email_message(intent, target)
    forged = monitors.artifacts.put(
        outgoing,
        source_id="notification:outgoing:" + intent.notification_id,
        source_uri="outgoing://explicit/message",
        known_at=monitors.clock(),
        media_type="message/rfc822",
    )
    with pytest.raises(CoreError):
        confirm_delivery(
            store,
            intent.notification_id,
            profile,
            ObservationReference.from_observation(forged, event_at=forged.known_at),
        )
    incoming = (
        b"Delivered-To: to@example.test\r\n"
        b"Received: from relay by mailbox; Thu, 1 Jan 2026 00:00:06 +0000\r\n" + outgoing
    )
    original = monitors.artifacts.put(
        incoming,
        source_id="notification:mailbox:explicit:1",
        source_uri="mailbox://explicit/1/messages/inbox-17",
        known_at=monitors.clock(),
        media_type="message/rfc822",
    )
    reference = ObservationReference.from_observation(original, event_at=original.known_at)
    decision = confirm_delivery(store, intent.notification_id, profile, reference)
    assert (
        decision.state == "receiver_confirmed" and store.delivered(intent.notification_id) is True
    )
    assert confirm_delivery(store, intent.notification_id, profile, reference) == decision
    assert store.monitors.action_events(action_id)[-1].state == "acknowledged"


@pytest.mark.parametrize("prior_state", ["unknown", "armed"])
async def test_unknown_send_requires_real_readback_not_boolean_attestation(
    tmp_path: Path, prior_state: str
) -> None:
    monitors, action_id = notification_environment(tmp_path, "telegram")
    store = NotificationStore(monitors)
    intent = store.prepare(action_id)
    target = ResolvedTarget(SecretStr("-1234"), credential=SecretStr("123456:private"))
    profile = telegram_profile(target)
    store.arm(intent, profile, str(uuid4()))
    monitors.clock = lambda: NOW + timedelta(seconds=8)
    if prior_state == "unknown":
        fact = store.record_reply(
            intent,
            profile,
            ChannelReply(NOW + timedelta(seconds=6), error="transport_error"),
            destination="-1234",
        )
        store.settle(intent, fact)
    original = monitors.artifacts.put(
        b'{"received":true}',
        source_id="notification:chat:explicit:1",
        source_uri="telegram-chat://explicit/1/messages/17",
        known_at=monitors.clock(),
        media_type="application/json",
    )
    with pytest.raises((CoreError, ValueError)):
        confirm_delivery(
            store,
            intent.notification_id,
            profile,
            ObservationReference.from_observation(original, event_at=original.known_at),
        )
    assert store.delivered(intent.notification_id) is False
    assert store.monitors.action_events(action_id)[-1].state == prior_state
    actual = monitors.artifacts.put(
        chat_readback(intent),
        source_id="notification:chat:explicit:1",
        source_uri="telegram-chat://explicit/1/messages/17",
        known_at=monitors.clock(),
        media_type="application/json",
    )
    confirm_delivery(
        store,
        intent.notification_id,
        profile,
        ObservationReference.from_observation(actual, event_at=actual.known_at),
    )
    assert store.delivered(intent.notification_id) is True
    receiver = Receiver(store)
    await Notifier(store, (profile,), lambda _p: target, receiver).dispatch_once()
    assert receiver.calls == 0
    assert store.monitors.action_events(action_id)[-1].state == (
        "unknown" if prior_state == "unknown" else "acknowledged"
    )
