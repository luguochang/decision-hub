import json
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import SecretStr

from packages.core_v3.monitoring.notification_channels import ChannelReply
from packages.core_v3.monitoring.notification_config import NotificationProfile, ResolvedTarget
from packages.core_v3.monitoring.notification_storage import NotificationStore

from .test_checks import NOW
from .test_notification_support import notification_environment


@pytest.mark.parametrize("variant", ["nested_key", "too_deep", "duplicate_key"])
def test_json_escaped_credential_in_nested_key_is_not_retained_as_original(
    tmp_path: Path, variant: str
) -> None:
    monitors, action = notification_environment(tmp_path, "telegram")
    store = NotificationStore(monitors)
    intent = store.prepare(action)
    secret = "123456:PRIVATE_SYNTHETIC_SECRET"
    target = ResolvedTarget(SecretStr("-1234"), credential=SecretStr(secret))
    profile = NotificationProfile(
        profile_id="explicit",
        revision=1,
        channel="telegram",
        destination_reference="CHAT",
        destination_sha256=target.destination_sha256,
        credential_reference="BOT",
    )
    store.arm(intent, profile, str(uuid4()))
    body = {
        "ok": True,
        "result": {
            "chat": {"id": -1234},
            "message_id": 17,
            "date": int((NOW + timedelta(seconds=6)).timestamp()),
            "text": intent.text,
        },
        "extra": [{"nested": {secret: "not a credential value"}}],
    }
    raw = json.dumps(body).replace(secret, "".join(f"\\u{ord(c):04x}" for c in secret)).encode()
    if variant == "too_deep":
        escaped = (
            json.dumps(secret).replace(secret, "".join(f"\\u{ord(c):04x}" for c in secret)).encode()
        )
        raw = b'{"value":' + b"[" * 250 + escaped + b"]" * 250 + b"}"
    elif variant == "duplicate_key":
        raw = raw[:-1] + b',"extra":null}'
    assert secret.encode() not in raw
    monitors.clock = lambda: NOW + timedelta(seconds=8)
    fact = store.record_reply(
        intent,
        profile,
        ChannelReply(NOW + timedelta(seconds=6), status=200, body=raw),
        destination="-1234",
        secrets=target.secrets,
    )
    assert fact.state == "unknown" and fact.receipt is not None
    receipt = json.loads(monitors.artifacts.read(fact.receipt.content_sha256))
    assert receipt["safe_response_body_b64"] is None
    assert receipt["full_original_retained"] is False and receipt["original_byte_length"] == len(
        raw
    )
