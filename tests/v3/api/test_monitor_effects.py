from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from apps.api_v3.main import create_app
from packages.core_v3.monitoring.followup_dispatch import FollowupDispatcher
from packages.core_v3.monitoring.notification_channels import ChannelReply
from packages.core_v3.monitoring.notification_config import (
    NotificationProfile,
    ResolvedTarget,
    SmtpSettings,
)
from packages.core_v3.monitoring.notification_storage import NotificationStore
from packages.core_v3.monitoring.read_models import MonitorDetail
from packages.core_v3.research.request_queue import RequestStore
from tests.v3.monitoring.test_checks import NOW
from tests.v3.monitoring.test_notification_support import notification_environment


def test_smtp_250_is_channel_acceptance_and_get_never_uses_a_live_delivery_boolean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monitors, action_id = notification_environment(tmp_path, "email")
    notifications = NotificationStore(monitors)
    intent = notifications.prepare(action_id)
    target = ResolvedTarget(SecretStr("to@example.test"), sender=SecretStr("from@example.test"))
    profile = NotificationProfile(
        profile_id="explicit",
        revision=1,
        channel="email",
        destination_reference="TO",
        destination_sha256=target.destination_sha256,
        credential_reference="PASSWORD_REF",
        smtp=SmtpSettings(
            host="smtp.example.test",
            port=587,
            tls="starttls",
            sender_reference="FROM",
            username_reference="USER",
        ),
    )
    notifications.arm(intent, profile, str(uuid4()))
    monitors.clock = lambda: NOW + timedelta(seconds=7)
    fact = notifications.record_reply(
        intent,
        profile,
        ChannelReply(NOW + timedelta(seconds=6), smtp_code=250),
        destination="to@example.test",
    )
    notifications.settle(intent, fact)
    assert notifications.delivered(intent.notification_id) is False

    def untrusted_boolean(*_args: object) -> bool:
        return True

    monkeypatch.setattr(NotificationStore, "delivered", untrusted_boolean)
    response = TestClient(create_app(monitors=monitors, notifications=notifications)).get(
        f"/api/v3/monitors/{intent.action.monitor_id}"
    )
    assert response.status_code == 200, response.text
    assert (
        MonitorDetail.model_validate_json(response.content).view.revision.monitor_id
        == intent.action.monitor_id
    )
    actual = next(
        item["notification"]
        for item in response.json()["actions"]
        if item["action"]["action_id"] == action_id
    )
    assert actual["state"] == "transport_accepted"
    assert not any(item["state"] == "receiver_confirmed" for item in actual["facts"])
    assert "to@example.test" not in response.text and "PASSWORD_REF" not in response.text


def test_followup_ack_only_exposes_one_queued_request_without_inventing_a_run(
    tmp_path: Path,
) -> None:
    monitors, _ = notification_environment(tmp_path)
    requests = RequestStore(monitors.db_path, clock=monitors.clock)
    action = next(item for item in monitors.pending_actions() if item.kind == "followup")
    assert FollowupDispatcher(monitors, requests).dispatch() == 1
    response = TestClient(create_app(monitors=monitors, requests=requests)).get(
        f"/api/v3/monitors/{action.monitor_id}"
    )
    assert response.status_code == 200, response.text
    assert (
        MonitorDetail.model_validate_json(response.content).view.revision.monitor_id
        == action.monitor_id
    )
    actual = next(
        item for item in response.json()["actions"] if item["action"]["kind"] == "followup"
    )
    assert actual["events"][-1]["state"] == "acknowledged"
    assert actual["followup"]["request_id"] == action.request_id
    assert actual["followup"]["status"] == "queued"
    assert actual["followup"]["state"] is None and actual["followup"]["report_id"] is None
