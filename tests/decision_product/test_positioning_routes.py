from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

NOW = datetime(2026, 11, 1, 16, tzinfo=UTC)


def client(root):
    from apps.hub_api.positioning_routes import positioning_overview_router

    def owner(request, response, mutate):
        assert not mutate
        if request.headers.get("x-test-owner") != "fixture-owner":
            raise HTTPException(403, "owner_required")
        return "fixture-owner"

    app = FastAPI()
    app.include_router(
        positioning_overview_router(owner=owner, data_root=root, now=lambda: NOW),
        prefix="/v1/decision-settings",
    )
    return TestClient(app)


def test_owner_required_and_empty_read_does_not_create_store(tmp_path):
    with client(tmp_path / "state") as http:
        assert http.get("/v1/decision-settings/research/positioning").status_code == 403
        value = http.get(
            "/v1/decision-settings/research/positioning", headers={"x-test-owner": "fixture-owner"}
        )
    assert value.status_code == 200
    assert value.headers["cache-control"] == "no-store"
    assert value.json()["owner_id"] == "fixture-owner"
    assert len(value.json()["instruments"]) == 2
    assert not (tmp_path / "state").exists()


@pytest.mark.parametrize(
    "cutoff", ["2026-11-01T16:00:00", (NOW + timedelta(seconds=1)).isoformat()]
)
def test_naive_or_future_as_of_rejected(tmp_path, cutoff):
    with client(tmp_path) as http:
        result = http.get(
            "/v1/decision-settings/research/positioning",
            params={"as_of": cutoff},
            headers={"x-test-owner": "fixture-owner"},
        )
    assert result.status_code == 422


def test_corrupt_saved_evaluation_is_explicit_failure(tmp_path):
    (tmp_path / "latest.json").write_text("{broken", encoding="utf-8")
    with client(tmp_path) as http:
        value = http.get(
            "/v1/decision-settings/research/positioning", headers={"x-test-owner": "fixture-owner"}
        )
    assert value.status_code == 502
    assert value.json()["detail"] == "positioning_snapshot_invalid"
