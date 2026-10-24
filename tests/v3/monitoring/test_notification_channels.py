import json
from datetime import timedelta
from pathlib import Path

from packages.core_v3.monitoring.notification_channels import ChannelReply, classify_reply
from packages.core_v3.monitoring.notification_config import NotificationProfile
from packages.core_v3.monitoring.notification_storage import NotificationStore

from .test_checks import NOW
from .test_notification_support import notification_environment


def profile(channel: str = "webhook") -> NotificationProfile:
    return NotificationProfile.model_validate(
        {
            "profile_id": "explicit",
            "revision": 1,
            "channel": channel,
            "destination_reference": "TARGET",
            "destination_sha256": "a" * 64,
            "credential_reference": "TOKEN" if channel == "telegram" else None,
            "ack_contract": "notification_ack_v1" if channel == "webhook" else None,
        }
    )


def test_http200_empty_or_wrong_ack_never_becomes_delivery(tmp_path: Path) -> None:
    monitors, action = notification_environment(tmp_path)
    intent = NotificationStore(monitors).prepare(action)
    now = NOW + timedelta(seconds=6)
    for body in (b"", b'{"received":true}', b'{"received":1}'):
        result = classify_reply(profile(), intent, ChannelReply(now, status=200, body=body))
        assert result.state == "unknown" and result.safe_original is None
    ack = {
        "schema_version": 1,
        "notification_id": intent.notification_id,
        "payload_sha256": intent.payload_sha256,
        "received": True,
        "received_at": now.isoformat(),
        "receipt_id": "96f68567-28a4-4c1b-885c-edbd751f6886",
    }
    body = json.dumps(ack).encode()
    result = classify_reply(profile(), intent, ChannelReply(now, status=200, body=body))
    assert result.state == "receiver_confirmed" and result.safe_original == body


def test_smtp250_is_transport_acceptance_not_receiver_delivery(tmp_path: Path) -> None:
    monitors, action = notification_environment(tmp_path, "email")
    intent = NotificationStore(monitors).prepare(action)
    result = classify_reply(
        profile("email"), intent, ChannelReply(NOW + timedelta(seconds=6), smtp_code=250)
    )
    assert result.state == "transport_accepted"


def test_telegram_requires_matching_identity_body_and_real_message_clock(tmp_path: Path) -> None:
    monitors, action = notification_environment(tmp_path, "telegram")
    intent = NotificationStore(monitors).prepare(action)
    now = NOW + timedelta(seconds=6)
    message = {
        "message_id": 17,
        "date": int(now.timestamp()),
        "chat": {"id": -1234},
        "text": intent.text,
    }
    good = ChannelReply(now, status=200, body=json.dumps({"ok": True, "result": message}).encode())
    assert (
        classify_reply(profile("telegram"), intent, good, destination="-1234").state
        == "transport_accepted"
    )
    for changed in (
        {"date": 0},
        {"message_id": True},
        {"chat": {"id": -1235}},
        {"text": "another notification"},
    ):
        reply = ChannelReply(
            now,
            status=200,
            body=json.dumps({"ok": True, "result": {**message, **changed}}).encode(),
        )
        assert (
            classify_reply(profile("telegram"), intent, reply, destination="-1234").state
            == "unknown"
        )
