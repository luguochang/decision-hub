from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from apps.hub_api.positioning_events_routes import positioning_events_router


def test_owner_required_and_read_only_no_store(tmp_path):
    def owner(request, response, mutation=False):
        assert mutation is False
        if request.headers.get("authorization") != "fixture-owner":
            raise HTTPException(403)
        return "owner"

    material = tmp_path / "material.json"
    material.write_text('{"events": []}')
    before = material.read_bytes()
    app = FastAPI()
    app.include_router(
        positioning_events_router(
            owner=owner, material_path=material, now=lambda: datetime(2026, 11, 1, tzinfo=UTC)
        )
    )
    with TestClient(app) as client:
        assert client.get("/research/positioning-events").status_code == 403
        response = client.get(
            "/research/positioning-events", headers={"authorization": "fixture-owner"}
        )
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json()["schema_version"] == "positioning-events.v1"
        assert (
            client.get(
                "/research/positioning-events?as_of=2026-11-01T00:00:00",
                headers={"authorization": "fixture-owner"},
            ).status_code
            == 422
        )
    assert list(tmp_path.iterdir()) == [material]
    assert material.read_bytes() == before
