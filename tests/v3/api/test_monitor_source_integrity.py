from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from apps.api_v3.main import create_app
from packages.core_v3.monitoring.models import MonitorSpec, canonical, digest
from packages.core_v3.monitoring.outbox import insert_event, stamp
from packages.core_v3.monitoring.persistence import connection, encoded
from packages.core_v3.monitoring.records import EMPTY_HASH, ConditionEvaluation, MonitorAction
from tests.v3.monitoring.test_notification_support import notification_environment

from .monitor_support import NOW, environment, spec


def test_valid_action_body_hash_cannot_rebind_a_trigger_to_another_asset(tmp_path: Path) -> None:
    monitors, action_id = notification_environment(tmp_path)
    action = next(item for item in monitors.pending_actions() if item.action_id == action_id)
    body = action.model_dump(mode="json", exclude={"action_id"})
    body["symbol"] = "ETH-USDT-PERP"
    forged = MonitorAction.model_validate({**body, "action_id": "action-" + digest(body)})
    raw, hashed = encoded(forged)
    with connection(monitors.db_path, write=True) as db:
        db.execute(
            "INSERT INTO monitor_outbox VALUES (?,?,?,?,?)",
            (forged.action_id, forged.trigger_id, forged.kind, raw, hashed),
        )
        insert_event(
            db,
            {
                "action_id": forged.action_id,
                "sequence": 0,
                "state": "pending",
                "owner": None,
                "recorded_at": stamp(monitors.clock()),
                "reason": None,
                "receipt_sha256": None,
                "previous_hash": EMPTY_HASH,
            },
        )
    result = TestClient(create_app(monitors=monitors)).get(f"/api/v3/monitors/{action.monitor_id}")
    assert result.status_code == 409
    assert result.json()["detail"]["code"] == "replay_mismatch"


def test_trigger_without_actions_still_requires_the_current_definition_hash(tmp_path: Path) -> None:
    env = environment(tmp_path)
    monitor_id = str(uuid4())
    definition = MonitorSpec.model_validate(
        {
            **spec().model_dump(mode="python"),
            "origin": "manual_time",
            "notifications": (),
            "condition": {"kind": "time_reached", "at": NOW},
        }
    )
    env.monitors.create(monitor_id, definition, command_id=str(uuid4()))
    env.monitors.clock = lambda: NOW + timedelta(seconds=5)
    commit = env.monitors.record_check(
        monitor_id,
        revision=1,
        generation=1,
        tick_at=NOW,
        evaluation=ConditionEvaluation(
            result="match", checked_at=env.monitors.clock(), evaluation_version="fixture"
        ),
    )
    assert commit.trigger is not None and env.monitors.pending_actions() == ()
    body = commit.trigger.model_dump(mode="json")
    body["definition_sha256"] = "0" * 64
    with connection(env.monitors.db_path, write=True) as db:
        db.execute("DROP TRIGGER monitor_triggers_reject_update")
        db.execute(
            "UPDATE monitor_triggers SET body_json=?,body_sha256=? WHERE trigger_id=?",
            (canonical(body), digest(body), commit.trigger.trigger_id),
        )
    result = env.client.get(f"/api/v3/monitors/{monitor_id}")
    assert result.status_code == 409
