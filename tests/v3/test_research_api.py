"""注入独立库的 API 契约：受理与研究状态分离，不伪造报告。"""

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api_v3.main import create_app
from packages.core_v3.research.state_machine import ResearchStage, ResearchStore


def payload(request_id: str | None = None) -> dict[str, str]:
    return {"request_id": request_id or str(uuid4()), "symbol": "BTC-USDT-PERP", "horizon": "4h"}


def test_post_duplicate_conflict_and_unknown(tmp_path: Path) -> None:
    path = tmp_path / "api.sqlite3"
    with TestClient(create_app(db_path=path)) as client:
        body = payload()
        response = client.post("/api/v3/research", json=body)
        assert response.status_code == 202
        assert response.json()["request_id"] == body["request_id"]
        assert response.json()["status"] == "queued"
        assert response.json()["run"] is None and response.json()["report_id"] is None
        assert client.post("/api/v3/research", json=body).status_code == 200
        conflict = client.post("/api/v3/research", json={**body, "symbol": "ETH-USDT-PERP"})
        assert conflict.status_code == 409
        assert conflict.json()["detail"]["reason"] == "request_conflict"
        assert client.get(f"/api/v3/research/{uuid4()}").status_code == 404
    with TestClient(create_app(db_path=path)) as reopened:
        assert reopened.get(f"/api/v3/research/{body['request_id']}").json()["run"] is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("symbol", "SOL-USDT-PERP"),
        ("horizon", "24h"),
        ("request_id", "bad-id"),
        ("unknown", "extra"),
    ],
)
def test_invalid_requests_never_enqueue(tmp_path: Path, field: str, value: str) -> None:
    with TestClient(create_app(db_path=tmp_path / "api.sqlite3")) as client:
        response = client.post("/api/v3/research", json={**payload(), field: value})
        assert response.status_code == 422


def test_actual_run_progress_excludes_checkpoint_and_unverified_report(tmp_path: Path) -> None:
    path = tmp_path / "api.sqlite3"
    with TestClient(create_app(db_path=path)) as client:
        body = payload()
        client.post("/api/v3/research", json=body)
        store = ResearchStore(path)
        run = store.create_run(
            body["request_id"], body["symbol"], body["horizon"], datetime(2026, 1, 1, tzinfo=UTC)
        )
        store.transition(
            run.run_id,
            ResearchStage.PREPARE,
            {"token": "sensitive", "report_id": "not-readable"},
            run.version,
        )
        response = client.get(f"/api/v3/research/{run.run_id}")
        assert response.status_code == 200
        assert response.json()["run"]["state"] == "running"
        assert response.json()["run"]["stage"] == "prepare"
        assert response.json()["run"]["as_of"] == "2026-01-01T00:00:00Z"
        assert response.json()["report_id"] is None
        assert "checkpoint" not in response.text and "sensitive" not in response.text


def test_create_app_and_health_do_not_create_database(tmp_path: Path) -> None:
    path = tmp_path / "untouched" / "api.sqlite3"
    with TestClient(create_app(db_path=path)) as client:
        assert client.get("/health").json() == {"status": "ok"}
    assert not path.exists()
