import json
from datetime import timedelta
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api_v3.main import create_app
from packages.core_v3.monitoring.records import ConditionEvaluation

from .monitor_support import NOW, environment, spec


def test_unconfigured_monitor_api_is_unavailable_without_creating_a_database(
    tmp_path: Path,
) -> None:
    path = tmp_path / "absent.sqlite3"
    client = TestClient(create_app(db_path=path))
    assert client.get("/api/v3/monitors").status_code == 503
    assert client.get("/health").json() == {"status": "ok"}
    assert not path.exists()


def test_create_idempotency_command_recovery_and_decimal_original(tmp_path: Path) -> None:
    env = environment(tmp_path)
    monitor_id, command_id = str(uuid4()), str(uuid4())
    body = {
        "monitor_id": monitor_id,
        "command_id": command_id,
        "spec": spec().model_dump(mode="json"),
    }
    first = env.client.post("/api/v3/monitors", json=body)
    assert first.status_code == 200, first.text
    assert env.client.post("/api/v3/monitors", json=body).json() == first.json()
    recovered = env.client.get(f"/api/v3/monitor-commands/{command_id}")
    assert recovered.status_code == 200
    assert recovered.json() == first.json()["committed"]
    assert recovered.json()["spec"]["condition"]["threshold"] == "80000.000000000000000001"
    assert len(env.monitors.list()) == 1
    body["spec"] = spec().model_copy(update={"label": "conflicting"}).model_dump(mode="json")
    assert env.client.post("/api/v3/monitors", json=body).status_code == 409
    assert len(env.monitors.list()) == 1


@pytest.mark.parametrize(
    "fault", ["duplicate", "nan", "float_price", "extra_secret", "oversize", "decimal_overflow"]
)
def test_invalid_json_cannot_commit_or_echo_submitted_secrets(tmp_path: Path, fault: str) -> None:
    env = environment(tmp_path)
    body = {
        "monitor_id": str(uuid4()),
        "command_id": str(uuid4()),
        "spec": spec().model_dump(mode="json"),
    }
    data = cast(dict[str, object], body["spec"])
    condition = cast(dict[str, object], data["condition"])
    if fault == "float_price":
        condition["threshold"] = 80000.0
    elif fault == "nan":
        condition["threshold"] = float("nan")
    elif fault == "decimal_overflow":
        condition["threshold"] = "1e9999999999999999999999999999999999999"
    elif fault == "extra_secret":
        body["secret"] = "SYNTHETIC-DO-NOT-ECHO"
    raw = json.dumps(body).encode()
    if fault == "duplicate":
        raw = raw[:-1] + b',"command_id":"duplicate-secret"}'
    elif fault == "oversize":
        raw += b" " * 65536
    result = env.client.post(
        "/api/v3/monitors", content=raw, headers={"content-type": "application/json"}
    )
    assert result.status_code in (413, 422)
    assert "SYNTHETIC-DO-NOT-ECHO" not in result.text and "duplicate-secret" not in result.text
    assert env.monitors.list() == ()


def test_external_origin_rejected_before_a_command_is_committed(tmp_path: Path) -> None:
    env = environment(tmp_path)
    result = env.client.post(
        "/api/v3/monitors",
        json={
            "monitor_id": str(uuid4()),
            "command_id": str(uuid4()),
            "spec": spec().model_dump(mode="json"),
        },
        headers={"origin": "https://foreign.invalid"},
    )
    assert result.status_code == 403
    assert env.monitors.list() == ()


def test_worker_generation_rejects_stale_edit_and_new_revision_has_no_old_check(
    tmp_path: Path,
) -> None:
    env = environment(tmp_path)
    monitor_id = str(uuid4())
    env.monitors.create(monitor_id, spec(), command_id=str(uuid4()))
    env.monitors.clock = lambda: NOW + timedelta(seconds=5)
    env.monitors.record_check(
        monitor_id,
        revision=1,
        generation=1,
        tick_at=NOW,
        evaluation=ConditionEvaluation(
            result="unknown",
            checked_at=env.monitors.clock(),
            reason="missing_source",
            evaluation_version="fixture",
        ),
    )
    edit = {
        "command_id": str(uuid4()),
        "expected_revision": 1,
        "expected_generation": 1,
        "spec": spec().model_dump(mode="json"),
    }
    assert env.client.post(f"/api/v3/monitors/{monitor_id}/revisions", json=edit).status_code == 409
    current = env.client.get(f"/api/v3/monitors/{monitor_id}").json()
    assert current["view"]["generation"] == 2
    assert current["latest_check"]["evaluation"]["result"] == "unknown"
    edit["command_id"], edit["expected_generation"] = str(uuid4()), 2
    assert env.client.post(f"/api/v3/monitors/{monitor_id}/revisions", json=edit).status_code == 200
    assert env.client.get(f"/api/v3/monitors/{monitor_id}").json()["latest_check"] is None
    history = env.client.get(f"/api/v3/monitors/{monitor_id}/history").json()
    assert len(history["logs"]) == 1 and len(history["revisions"]) == 2
