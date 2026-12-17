from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api_v3.main import create_app
from packages.core_v3.monitoring.models import MonitorSpec
from packages.core_v3.monitoring.notification_storage import NotificationStore
from packages.core_v3.monitoring.read_models import PublicProfileSummary
from packages.core_v3.monitoring.read_queries import MonitorReadQueries
from packages.core_v3.monitoring.records import ConditionEvaluation
from packages.core_v3.research.request_queue import RequestStore
from tests.v3.monitoring.test_notification_support import notification_environment

from .monitor_support import NOW, environment, spec


def test_disable_idempotency_and_paginated_list_keep_inactive_monitors(tmp_path: Path) -> None:
    env = environment(tmp_path)
    ids = [str(uuid4()) for _ in range(3)]
    for monitor_id in ids:
        env.monitors.create(monitor_id, spec(), command_id=str(uuid4()))
    command = {"command_id": str(uuid4()), "expected_revision": 1, "expected_generation": 1}
    disabled = env.client.post(f"/api/v3/monitors/{ids[0]}/disable", json=command)
    assert disabled.status_code == 200
    assert (
        env.client.post(f"/api/v3/monitors/{ids[0]}/disable", json=command).json()
        == disabled.json()
    )
    first = env.client.get("/api/v3/monitors?limit=2").json()
    second = env.client.get(
        "/api/v3/monitors", params={"cursor": first["next_cursor"], "limit": 2}
    ).json()
    items = [*first["items"], *second["items"]]
    assert {item["view"]["revision"]["monitor_id"] for item in items} == set(ids)
    assert len(items) == 3 and second["next_cursor"] is None
    assert sum(item["view"]["status"] == "disabled" for item in items) == 1


def test_get_does_not_prepare_notification_or_hide_pending_followup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monitors, action_id = notification_environment(tmp_path)
    notifications = NotificationStore(monitors)
    monitor_id = monitors.pending_actions()[0].monitor_id
    app = create_app(monitors=monitors, notifications=notifications)
    client = TestClient(app)

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("GET 不能准备或发送通知")

    monkeypatch.setattr(NotificationStore, "prepare", forbidden)
    before = monitors.pending_actions()
    first = client.get(f"/api/v3/monitors/{monitor_id}")
    assert first.status_code == 200, first.text
    actions = first.json()["actions"]
    notification = next(item for item in actions if item["action"]["action_id"] == action_id)
    assert notification["notification"]["state"] == "not_prepared"
    assert notification["notification"]["notification_id"] is None
    followup = next(item for item in actions if item["action"]["kind"] == "followup")
    assert followup["followup"]["status"] == "not_enqueued"
    assert followup["followup"]["report_id"] is None
    assert monitors.pending_actions() == before


def test_profile_catalog_exposes_only_pinned_public_references(tmp_path: Path) -> None:
    env = environment(tmp_path)
    assert env.client.get("/api/v3/monitor-profiles").json() == {
        "state": "not_configured",
        "profiles": [],
    }
    profile = PublicProfileSummary(channel="email", profile_id="desk", profile_revision=7)
    client = TestClient(create_app(monitors=env.monitors, monitor_profiles=(profile,)))
    assert client.get("/api/v3/monitor-profiles").json() == {
        "state": "configured",
        "profiles": [{"channel": "email", "profile_id": "desk", "profile_revision": 7}],
    }


def test_time_commands_preserve_aware_microseconds_and_reject_naive_input(tmp_path: Path) -> None:
    env = environment(tmp_path)
    original = spec().model_dump(mode="json")
    original["origin"] = "manual_time"
    original["condition"] = {"kind": "time_reached", "at": "2026-01-01T08:00:01.123456+08:00"}
    body = {"monitor_id": str(uuid4()), "command_id": str(uuid4()), "spec": original}
    result = env.client.post("/api/v3/monitors", json=body)
    assert result.status_code == 200
    assert result.json()["committed"]["spec"]["condition"]["at"] == "2026-01-01T00:00:01.123456Z"
    original["condition"] = {"kind": "time_reached", "at": "2026-01-01T00:00:01.123456"}
    body["monitor_id"], body["command_id"] = str(uuid4()), str(uuid4())
    assert env.client.post("/api/v3/monitors", json=body).status_code == 422
    assert len(env.monitors.list()) == 1


@pytest.mark.parametrize("query", ["?limit=0", "?limit=101", "?limit=true", "?cursor=garbage"])
def test_invalid_page_parameters_are_input_errors_without_changing_facts(
    tmp_path: Path, query: str
) -> None:
    env = environment(tmp_path)
    response = env.client.get("/api/v3/monitors" + query)
    assert response.status_code == 422
    assert env.monitors.list() == ()


def test_read_projection_rejects_an_explicit_request_store_from_another_database(
    tmp_path: Path,
) -> None:
    env = environment(tmp_path)
    foreign = RequestStore(tmp_path / "foreign.sqlite3")
    with pytest.raises(ValueError):
        MonitorReadQueries(env.monitors, requests=foreign)


def test_recent_action_limit_is_explicit_and_never_dispatches_hidden_targets(
    tmp_path: Path,
) -> None:
    env = environment(tmp_path)
    monitor_id = str(uuid4())
    definition = MonitorSpec.model_validate(
        {
            **spec().model_dump(mode="python"),
            "origin": "manual_time",
            "condition": {"kind": "time_reached", "at": NOW},
            "notifications": tuple(
                {"channel": "email", "profile_id": f"desk{i}", "profile_revision": 1}
                for i in range(51)
            ),
        }
    )
    env.monitors.create(monitor_id, definition, command_id=str(uuid4()))
    env.monitors.clock = lambda: NOW + timedelta(seconds=5)
    env.monitors.record_check(
        monitor_id,
        revision=1,
        generation=1,
        tick_at=NOW,
        evaluation=ConditionEvaluation(
            result="match", checked_at=env.monitors.clock(), evaluation_version="fixture"
        ),
    )
    response = env.client.get(f"/api/v3/monitors/{monitor_id}")
    assert response.status_code == 200, response.text
    assert len(response.json()["actions"]) == 50
    assert response.json().get("actions_truncated") is True
    assert len(env.monitors.pending_actions()) == 51
