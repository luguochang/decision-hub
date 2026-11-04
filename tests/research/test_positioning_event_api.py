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


def test_date_and_recent_phase_api_retains_calendar_and_independent_audit(tmp_path):
    import hashlib
    import json

    import yaml

    now = datetime(2026, 11, 5, tzinfo=UTC)
    requirement = dict(event_key="election:US", family="us_federal_election", phase="voting",
        scheduled_at=None, scheduled_date="2026-11-03", time_precision="date",
        source_timezone=None, jurisdiction="US", known_at="2026-11-04T00:00:00Z",
        source_url="https://www.fec.gov/")
    coverage = tmp_path / "coverage.yaml"
    coverage.write_text(yaml.safe_dump(dict(schema_version="event-coverage.v1",
        known_at="2026-11-04T00:00:00Z", review_window={"start":"2026-11-01","end":"2026-12-31"},
        review_domains=[], required_events=[requirement])), encoding="utf-8")
    material = tmp_path / "material.json"
    material.write_text(json.dumps(dict(events=[requirement], coverage_manifest=dict(
        path=str(coverage), sha256=hashlib.sha256(coverage.read_bytes()).hexdigest()))),
        encoding="utf-8")
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    app = FastAPI()
    app.include_router(positioning_events_router(owner=lambda *args: "owner",
        material_path=material, now=lambda: now, positioning_root=tmp_path / "runtime"))
    with TestClient(app) as client:
        response = client.get("/research/positioning-events")
        assert response.status_code == 200
        body = response.json()
        assert body["events"][0]["scheduled_at"] is None
        assert body["events"][0]["scenarios"] == []
        assert body["coverage_audit"]["status"] == "incomplete"
        past = client.get("/research/positioning-events?as_of=2026-11-03T00:00:00Z")
        assert past.json()["events"] == []
    assert before == {path.name: path.read_bytes() for path in tmp_path.iterdir()}


def test_malformed_independent_manifest_returns_explicit_material_error(tmp_path):
    import hashlib
    import json

    coverage = tmp_path / "malformed.yaml"
    coverage.write_text("schema_version: event-coverage.v1\nknown_at: [invalid]\n",
                        encoding="utf-8")
    material = tmp_path / "material.json"
    material.write_text(json.dumps({"events": [], "coverage_manifest": {
        "path": str(coverage), "sha256": hashlib.sha256(coverage.read_bytes()).hexdigest()}}),
        encoding="utf-8")
    app = FastAPI()
    app.include_router(positioning_events_router(owner=lambda *args: "owner",
        material_path=material, now=lambda: datetime(2026, 11, 5, tzinfo=UTC)))
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/research/positioning-events")
        assert response.status_code == 409
        assert response.json()["detail"] == "event_frozen_material_invalid"
