"""Official approximate clocks and date ranges must survive the real read chain."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from packages.kernel.decision_hub_kernel.application.perpetual_macro_context import (
    _research_calendar,
    freeze_macro_context,
    verify_macro_context,
)
from packages.kernel.decision_hub_kernel.application.positioning_event_cards import event_dashboard
from packages.kernel.decision_hub_kernel.application.positioning_event_catalog import load_catalog
from packages.kernel.decision_hub_kernel.application.positioning_event_timing import (
    timing_bounds,
    timing_fields,
)

AT = datetime(2026, 11, 5, tzinfo=UTC)
RELEASE = "mega_earnings:2026-11-17:earnings_release:US-NVDA"
COMMENT = "mega_earnings:2026-11-17:written_commentary:US-NVDA"


def stage(phase="earnings_release", **overrides):
    row = dict(
        event_key=RELEASE,
        family="mega_earnings",
        phase=phase,
        time_precision="date",
        scheduled_at=None,
        scheduled_date="2026-11-17",
        scheduled_end_date=None,
        source_timezone="America/Los_Angeles",
        jurisdiction="US-NVDA",
        window_start_at=None,
        window_end_at=None,
        timing_detail={"kind": "approximate_local_time", "local_time": "13:20"},
        known_at=(AT - timedelta(hours=1)).isoformat(),
        source_url="https://investor.nvidia.com/",
        measurement_eligible=False,
        gaps=["phase_measurement_unavailable"],
    )
    return row | overrides


def meeting(**overrides):
    return (
        stage(
            "policy_meeting",
            event_key="boj:2026-12-17/2026-12-18:policy_meeting:JP",
            family="boj",
            scheduled_date="2026-12-17",
            scheduled_end_date="2026-12-18",
            source_timezone="Asia/Tokyo",
            jurisdiction="JP",
            timing_detail=None,
            source_url="https://www.boj.or.jp/about/calendar/",
        )
        | overrides
    )


def test_approximate_clock_preserved_without_becoming_an_exact_instant():
    row = event_dashboard(load_catalog(), {"events": [stage()]}, AT, coverage_manifest={})[
        "events"
    ][0]
    assert row["scheduled_at"] is None and row["due_at"] is None
    assert row["timing_detail"] == {"kind": "approximate_local_time", "local_time": "13:20"}
    assert row["scheduled_end_date"] is None


def test_boj_date_range_preserves_inclusive_last_day_and_does_not_use_press_conference():
    row = event_dashboard(load_catalog(), {"events": [meeting()]}, AT, coverage_manifest={})[
        "events"
    ][0]
    assert row["phase"] == "policy_meeting"
    assert row["scheduled_date"] == "2026-12-17" and row["scheduled_end_date"] == "2026-12-18"
    assert row["scheduled_at"] is None and row["window_end_at"] is None
    assert timing_bounds(meeting())[1] == datetime(2026, 12, 18, 15, tzinfo=UTC)


def test_written_commentary_keeps_only_its_relative_stage_relation():
    comment = stage(
        "written_commentary",
        event_key=COMMENT,
        timing_detail={"kind": "after_stage", "event_key": RELEASE},
    )
    rows = event_dashboard(
        load_catalog(), {"events": [stage(), comment]}, AT, coverage_manifest={}
    )["events"]
    value = next(row for row in rows if row["event_key"] == COMMENT)
    assert value["timing_detail"] == {"kind": "after_stage", "event_key": RELEASE}
    assert value["scheduled_at"] is None and value["probabilities"] is None


@pytest.mark.parametrize(
    "change",
    [
        {"scheduled_end_date": "2026-11-16"},
        {"timing_detail": {"kind": "approximate_local_time", "local_time": "25:00"}},
        {
            "timing_detail": {"kind": "approximate_local_time", "local_time": "13:20"},
            "source_timezone": None,
            "jurisdiction": "US",
        },
        {"timing_detail": {"kind": "after_stage", "event_key": RELEASE}},
        {"time_precision": "exact", "scheduled_at": "2026-11-17T21:20:00Z", "scheduled_date": None},
    ],
)
def test_invalid_or_falsely_precise_phase_timing_is_rejected(change):
    with pytest.raises(ValueError):
        event_dashboard(load_catalog(), {"events": [stage(**change)]}, AT, coverage_manifest={})


@pytest.mark.parametrize(
    "change",
    [
        {"timing_detail": {"kind": "approximate_local_time", "local_time": "13:30"}},
        {"timing_detail": None},
    ],
)
def test_independent_requirement_rejects_wrong_or_missing_approximate_precision(change):
    expected = stage()
    manifest = dict(
        schema_version="event-coverage.v1",
        known_at=AT.isoformat(),
        review_window={"start": "2026-11-01", "end": "2026-12-31"},
        review_domains=[
            dict(
                domain="major_earnings",
                status="reviewed",
                source_url=expected["source_url"],
                checked_at=AT.isoformat(),
                expires_at=(AT + timedelta(days=1)).isoformat(),
            )
        ],
        required_events=[expected],
    )
    value = event_dashboard(
        load_catalog(), {"events": [stage(**change)]}, AT, coverage_manifest=manifest
    )
    assert expected["event_key"] in value["coverage_audit"]["missing_event_keys"]


def test_new_phase_does_not_inherit_measured_grade_from_same_family_call():
    material = dict(
        events=[stage()],
        measurements={
            "mega_earnings": dict(
                known_at=(AT - timedelta(hours=1)).isoformat(),
                measured_grade="A",
                measured_vol_ratio=1.3,
                sample_count=36,
                average_btc_impact=0.02,
                coverage={"phase_policy": "earnings_call_only"},
            )
        },
    )
    before = deepcopy(material)
    value = event_dashboard(load_catalog(), material, AT, coverage_manifest={})
    assert value["events"][0]["grade"] is None
    assert value["events"][0]["volatility_context"]["sample_count"] == 0
    assert material == before


def test_macro_calendar_retains_both_optional_precision_fields():
    material = {"events": [stage(), meeting()]}
    dashboard = event_dashboard(load_catalog(), material, AT, coverage_manifest={})
    value = _research_calendar(dashboard, material, AT)
    rows = [dict(zip(value["events_columns"], row, strict=True)) for row in value["events"]]
    assert rows[0]["timing_detail"]["local_time"] == "13:20"
    assert rows[1]["scheduled_end_date"] == "2026-12-18"


def test_legacy_exact_timing_without_new_fields_stays_compatible():
    fields = timing_fields(dict(scheduled_at="2026-11-17T22:00:00Z"))
    assert fields["scheduled_at"] == "2026-11-17T22:00:00+00:00"


@pytest.mark.parametrize(
    "change",
    [
        {"phase": "earnings_call"},
        {"family": "boj"},
        {"jurisdiction": "US-OTHER"},
        {"scheduled_date": "2026-11-18"},
        {"source_timezone": "America/New_York"},
        {"source_url": "https://example.com/other"},
        {"known_at": AT.isoformat()},
        {"source_sha256": "f" * 64},
    ],
)
def test_commentary_cannot_point_to_call_or_a_different_official_item(change):
    release = stage(**change)
    comment = stage(
        "written_commentary",
        event_key=COMMENT,
        timing_detail={"kind": "after_stage", "event_key": RELEASE},
    )
    with pytest.raises(ValueError):
        event_dashboard(load_catalog(), {"events": [release, comment]}, AT, coverage_manifest={})


@pytest.mark.parametrize(
    "field,value",
    [
        ("phase", "earnings_call"),
        ("jurisdiction", "US-OTHER"),
        ("source_url_index", 1),
        ("known_at_index", 1),
        ("drop_precision", "invalid_clock"),
        ("drop_precision", "wrong_release"),
    ],
)
def test_macro_verify_rejects_rehashed_cross_item_commentary(tmp_path, field, value):
    import json
    import os

    import yaml

    from packages.kernel.decision_hub_kernel.ports.market_path import canonical_hash

    catalog = tmp_path / "catalog.yaml"
    catalog.write_text(
        yaml.safe_dump(
            {
                "schema_version": "event-catalog.v1",
                "catalog": [
                    next(
                        row.model_dump() for row in load_catalog() if row.family == "mega_earnings"
                    )
                ],
            }
        ),
        encoding="utf-8",
    )
    publication_at = (AT - timedelta(hours=1)).timestamp()
    os.utime(catalog, (publication_at, publication_at))
    comment = stage(
        "written_commentary",
        event_key=COMMENT,
        timing_detail={"kind": "after_stage", "event_key": RELEASE},
    )
    path = tmp_path / "events.json"
    path.write_text(json.dumps({"events": [stage(), comment]}), encoding="utf-8")
    body = freeze_macro_context(
        AT, macro_root=tmp_path / "missing", catalog_path=catalog, events_path=path
    )
    verify_macro_context(body, AT)
    calendar = body["event_catalog"]
    calendar["source_urls"] = [stage()["source_url"], "https://example.com/another"]
    calendar["known_at"] = [stage()["known_at"], AT.isoformat()]
    columns = calendar["events_columns"]
    release = next(row for row in calendar["events"] if row[columns.index("event_key")] == RELEASE)
    if field == "drop_precision":
        removed = columns.index("time_precision")
        columns.pop(removed)
        for row in calendar["events"]:
            row.pop(removed)
        if value == "invalid_clock":
            release[columns.index("timing_detail")] = {
                "kind": "approximate_local_time",
                "local_time": "25:00",
            }
        else:
            release[columns.index("phase")] = "earnings_call"
    else:
        release[columns.index(field)] = value
    body["material_sha256"] = canonical_hash(
        {key: item for key, item in body.items() if key != "material_sha256"}
    )
    with pytest.raises(ValueError):
        verify_macro_context(body, AT)


def test_future_catalog_publication_is_unavailable_at_cutoff(tmp_path):
    import json
    import os

    import yaml

    catalog = tmp_path / "catalog.yaml"
    catalog.write_text(
        yaml.safe_dump(
            {
                "schema_version": "event-catalog.v1",
                "catalog": [
                    next(
                        row.model_dump() for row in load_catalog() if row.family == "mega_earnings"
                    )
                ],
            }
        ),
        encoding="utf-8",
    )
    publication_at = (AT + timedelta(seconds=1)).timestamp()
    os.utime(catalog, (publication_at, publication_at))
    events = tmp_path / "events.json"
    events.write_text(json.dumps({"events": [stage()]}), encoding="utf-8")
    body = freeze_macro_context(
        AT, macro_root=tmp_path / "missing", catalog_path=catalog, events_path=events
    )
    assert datetime.fromtimestamp(catalog.stat().st_mtime, UTC) > AT
    assert body["event_catalog"]["events"] == []
    assert body["event_gaps"] == ["event_catalog_unavailable:ValueError"]
    assert "catalog" not in body["event_sources"]
    verify_macro_context(body, AT)
