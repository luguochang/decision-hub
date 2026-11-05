"""Known official dates do not imply a known source timezone or release clock."""

import json
import os
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.hub_api.positioning_events_routes import positioning_events_router
from packages.kernel.decision_hub_kernel.application.perpetual_macro_context import (
    freeze_macro_context,
    verify_macro_context,
)
from packages.kernel.decision_hub_kernel.application.positioning_event_cards import event_dashboard
from packages.kernel.decision_hub_kernel.application.positioning_event_catalog import load_catalog
from packages.kernel.decision_hub_kernel.application.positioning_event_timing import (
    timing_bounds,
    timing_fields,
)
from packages.kernel.decision_hub_kernel.ports.market_path import canonical_hash

AT = datetime(2026, 11, 5, tzinfo=UTC)


def event(**changes: Any) -> dict[str, Any]:
    return dict(event_key="ecb:2026-12-17:policy_meeting:EA", family="ecb",
                phase="policy_meeting", time_precision="date", scheduled_at=None,
                scheduled_date="2026-12-17", scheduled_end_date="2026-12-18",
                source_timezone=None, jurisdiction="EA", window_start_at=None,
                window_end_at=None, timing_detail=None, known_at=AT.isoformat(),
                source_url="https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html",
                measurement_eligible=False, gaps=["phase_measurement_unavailable"]) | changes


def test_ea_unknown_timezone_date_is_valid_and_bounds_remain_conservative():
    fields = timing_fields(event())
    assert fields["source_timezone"] is None and fields["jurisdiction"] == "EA"
    assert timing_bounds(event()) == (
        datetime(2026, 12, 16, tzinfo=UTC), datetime(2026, 12, 20, tzinfo=UTC))
    card = event_dashboard(load_catalog(), {"events": [event()]}, AT)["events"][0]
    assert card["scheduled_at"] is None and card["due_at"] is None
    assert card["scenarios"] == [] and card["probabilities"] is None


@pytest.mark.parametrize("jurisdiction", [None, "", "   ", 0, True])
def test_unknown_timezone_requires_an_explicit_nonblank_jurisdiction(jurisdiction: Any) -> None:
    with pytest.raises(ValueError):
        timing_fields(event(jurisdiction=jurisdiction))


def test_ea_approximate_clock_still_requires_actual_timezone():
    with pytest.raises(ValueError, match="event_approximate_clock_invalid"):
        timing_fields(event(timing_detail={
            "kind": "approximate_local_time", "local_time": "13:20"}))
    assert timing_bounds(event(source_timezone="Europe/Berlin"))[1] == datetime(
        2026, 12, 18, 23, tzinfo=UTC)


def test_real_api_and_macro_freeze_keep_ea_unknown_timezone_and_reject_future_clock(
    tmp_path: Path,
) -> None:
    path = tmp_path / "events.json"
    path.write_text(json.dumps({"events": [event()]}), encoding="utf-8")
    app = FastAPI()
    app.include_router(positioning_events_router(
        owner=lambda *_: "owner", material_path=path, now=lambda: AT,
        positioning_root=tmp_path / "missing-positioning"))
    with TestClient(app) as client:
        response = client.get("/research/positioning-events")
    assert response.status_code == 200, response.text
    assert response.json()["events"][0]["jurisdiction"] == "EA"
    catalog = tmp_path / "catalog.yaml"
    catalog.write_text(yaml.safe_dump({"schema_version": "event-catalog.v1", "catalog": [
        next(row.model_dump() for row in load_catalog() if row.family == "ecb")]}),
        encoding="utf-8")
    publication_at = (AT - timedelta(hours=1)).timestamp()
    os.utime(catalog, (publication_at, publication_at))
    body = freeze_macro_context(AT, macro_root=tmp_path / "absent", catalog_path=catalog,
                                events_path=path)
    verify_macro_context(body, AT)
    calendar = body["event_catalog"]
    row = dict(zip(calendar["events_columns"], calendar["events"][0], strict=True))
    assert row["source_timezone"] is None and row["jurisdiction"] == "EA"
    assert row["scheduled_end_date"] == "2026-12-18" and row["scheduled_at"] is None
    broken = deepcopy(body)
    broken["event_catalog"]["known_at"][0] = (AT + timedelta(seconds=1)).isoformat()
    broken["material_sha256"] = canonical_hash({
        key: value for key, value in broken.items() if key != "material_sha256"})
    with pytest.raises(ValueError):
        verify_macro_context(broken, AT)


def test_unmeasured_exact_press_conference_has_no_family_scenario_slots():
    exact = event(event_key="ecb:2026-10-29:press_conference:EA", phase="press_conference",
                  time_precision="exact", scheduled_at="2026-10-29T13:45:00Z",
                  scheduled_date=None, scheduled_end_date=None)
    material = {"events": [exact]}
    card = event_dashboard(load_catalog(), material, AT)["events"][0]
    assert "phase_measurement_unavailable" in card["gaps"]
    assert card["scenarios"] == []
    assert card["grade"] is None and card["volatility_context"]["sample_count"] == 0
    assert card["probabilities"] is None
    exact["gaps"] = []
    assert len(event_dashboard(load_catalog(), material, AT)["events"][0]["scenarios"]) == 3
