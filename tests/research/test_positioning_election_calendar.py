"""Election dates remain useful without a price-direction model."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from packages.kernel.decision_hub_kernel.application.positioning_event_cards import event_dashboard
from packages.kernel.decision_hub_kernel.application.positioning_event_catalog import load_catalog

AT = datetime(2026, 11, 5, 0, tzinfo=UTC)
URL = "https://www.fec.gov/resources/cms-content/documents/2026pdates.pdf"


def election(**overrides):
    return (
        dict(
            event_key="us-election:2026:voting:US",
            family="us_federal_election",
            phase="voting",
            time_precision="date",
            scheduled_at=None,
            scheduled_date="2026-11-03",
            source_timezone=None,
            jurisdiction="US",
            known_at=(AT - timedelta(hours=1)).isoformat(),
            source_url=URL,
            measurement_eligible=False,
        )
        | overrides
    )


def manifest(required, **overrides):
    return (
        dict(
            schema_version="event-coverage.v1",
            known_at=AT.isoformat(),
            review_window={"start": "2026-11-01", "end": "2026-12-31"},
            review_domains=[
                dict(
                    domain="political",
                    status="reviewed",
                    source_url=URL,
                    checked_at=AT.isoformat(),
                    expires_at=(AT + timedelta(days=7)).isoformat(),
                )
            ],
            required_events=required,
        )
        | overrides
    )


def test_recent_date_only_election_visible_with_no_invented_direction_or_clock():
    out = event_dashboard(load_catalog(), {"events": [election()]}, AT)
    assert len(out["events"]) == 1
    card = out["events"][0]
    assert card["scheduled_at"] is None and card["due_at"] is None
    assert card["scheduled_date"] == "2026-11-03"
    assert card["source_timezone"] is None and card["jurisdiction"] == "US"
    assert card["scenarios"] == [] and card["probabilities"] is None
    assert card["grade"] is None
    assert "机制假设" in card["protective_guidance"]


def test_recent_precise_events_and_open_windows_survive_future_filter():
    exact = dict(
        event_key="cpi:recent",
        family="cpi",
        phase=None,
        scheduled_at=(AT - timedelta(days=2)).isoformat(),
        known_at=(AT - timedelta(days=3)).isoformat(),
        source_url=URL,
    )
    window = election(
        event_key="count:VA",
        phase="count_reporting",
        jurisdiction="US-VA",
        time_precision="window",
        scheduled_date=None,
        source_timezone="America/New_York",
        window_start_at=(AT - timedelta(days=9)).isoformat(),
        window_end_at=None,
    )
    out = event_dashboard(load_catalog(), {"events": [exact, window]}, AT)
    assert {e["event_key"] for e in out["events"]} == {"cpi:recent", "count:VA"}
    assert next(e for e in out["events"] if e["family"] == "cpi")["card_state"] == "released"
    assert (
        next(e for e in out["events"] if e["phase"] == "count_reporting")["card_state"]
        == "window_open"
    )
    assert (
        event_dashboard(load_catalog(), {"events": [exact]}, AT + timedelta(days=6))["events"] == []
    )


def test_today_acquired_calendar_never_becomes_yesterdays_prediction():
    assert (
        event_dashboard(load_catalog(), {"events": [election()]}, AT - timedelta(days=2))["events"]
        == []
    )


def test_independent_manifest_finds_arbitrary_unregistered_missing_event():
    required = election(family="unregistered_major_event", event_key="outside:any-year")
    out = event_dashboard(
        load_catalog(), {"events": []}, AT, coverage_manifest=manifest([required])
    )
    audit = out["coverage_audit"]
    assert audit["status"] == "incomplete"
    assert audit["missing_event_keys"] == ["outside:any-year"]
    assert audit["unregistered_families"] == ["unregistered_major_event"]


def test_reviewed_manifest_matches_identity_and_reports_missing_or_expired_checks():
    required = election()
    out = event_dashboard(
        load_catalog(), {"events": [required]}, AT, coverage_manifest=manifest([required])
    )
    assert out["coverage_audit"]["status"] == "verified"
    expired = manifest([required])
    expired["review_domains"][0]["expires_at"] = (AT - timedelta(seconds=1)).isoformat()
    out = event_dashboard(load_catalog(), {"events": [required]}, AT, coverage_manifest=expired)
    assert out["coverage_audit"]["unreviewed_or_stale_sources"] == ["political"]
    assert (
        event_dashboard(load_catalog(), {}, AT, coverage_manifest={})["coverage_audit"]["status"]
        == "unavailable"
    )


@pytest.mark.parametrize(
    "change",
    [
        {"scheduled_date": "2026-11-04"},
        {"phase": "poll_close"},
        {"jurisdiction": "US-CA", "source_timezone": "America/Los_Angeles"},
        {"known_at": (AT + timedelta(seconds=1)).isoformat()},
    ],
)
def test_same_family_wrong_date_phase_jurisdiction_or_future_material_is_not_coverage(change):
    required = election()
    out = event_dashboard(
        load_catalog(), {"events": [election(**change)]}, AT, coverage_manifest=manifest([required])
    )
    assert required["event_key"] in out["coverage_audit"]["missing_event_keys"]


@pytest.mark.parametrize(
    "changes,status",
    [
        ({"known_at": (AT + timedelta(seconds=1)).isoformat()}, "unavailable"),
        ({"review_domains": []}, "incomplete"),
        (
            {"review_domains": [dict(domain="political", status="not_reviewed", source_url=URL)]},
            "incomplete",
        ),
    ],
)
def test_unchecked_or_future_manifest_never_claims_complete(changes, status):
    out = event_dashboard(load_catalog(), {}, AT, coverage_manifest=manifest([], **changes))
    assert out["coverage_audit"]["status"] == status


def test_election_parsers_follow_source_date_and_state_timezone():
    from research.positioning_events.calendar_elections import (
        parse_election_calendar,
        parse_polling_schedule,
    )

    rows = parse_election_calendar("General Election Date 11/07/2028", URL, AT)
    assert rows[0]["scheduled_date"] == "2028-11-07" and rows[0]["scheduled_at"] is None
    assert parse_election_calendar("Nothing confirmed", URL, AT) == []
    rows = parse_polling_schedule(
        "November 3, 2026 polls open 6:00 a.m. to 7:00 p.m.",
        URL,
        AT,
        jurisdiction="US-VA",
        source_timezone="America/New_York",
    )
    assert rows[0]["scheduled_at"] == "2026-11-04T00:00:00+00:00"
    assert rows[1]["window_start_at"] == rows[0]["scheduled_at"]
    assert rows[1]["window_end_at"] is None


def test_append_material_preserves_old_measurements_and_event_information():
    from research.positioning_events.supplement import append_calendar_material

    base = {
        "events": [],
        "measurements": {"cpi": {"sample_count": 12}},
        "surprise_history": [{"original": "preserved"}],
        "source_receipts": [],
    }
    before = deepcopy(base)
    result = append_calendar_material(base, [election()], [], AT)
    assert base == before
    assert result["measurements"] == before["measurements"]
    assert result["surprise_history"] == before["surprise_history"]
    assert result["events"][0]["known_at"] == election()["known_at"]


def test_polling_parser_binds_general_election_section_not_prior_primary():
    from research.positioning_events.calendar_elections import parse_polling_schedule

    text = (
        "2026 Primary Election (June 2, 2026) polls open 7:00 a.m. to 8:00 p.m. "
        "2026 General Election (November 3, 2026) "
        "Tuesday, November 3: General Election - polls are open throughout the state "
        "from 7:00 a.m. to 8:00 p.m."
    )
    rows = parse_polling_schedule(
        text, URL, AT, jurisdiction="US-CA", source_timezone="America/Los_Angeles"
    )
    assert rows[0]["scheduled_at"] == "2026-11-04T04:00:00+00:00"


def test_polling_parser_ignores_article_publication_date():
    from research.positioning_events.calendar_elections import parse_polling_schedule

    text = (
        "Elections Posted on October 26, 2026. A general election will be held "
        "in Loudoun County Tuesday, November 3, 2026. "
        "Polls will be open from 6:00 a.m. to 7:00 p.m."
    )
    rows = parse_polling_schedule(
        text, URL, AT, jurisdiction="US-VA-Loudoun", source_timezone="America/New_York"
    )
    assert rows[0]["scheduled_at"] == "2026-11-04T00:00:00+00:00"


@pytest.mark.parametrize(
    "change",
    [
        {"time_precision": "exact", "scheduled_at": "2026-11-03T19:00:00"},
        {"time_precision": "date", "scheduled_at": AT.isoformat()},
        {"source_timezone": "Invalid/Timezone"},
        {
            "time_precision": "window",
            "scheduled_date": None,
            "window_start_at": AT.isoformat(),
            "window_end_at": (AT - timedelta(seconds=1)).isoformat(),
        },
    ],
)
def test_invalid_timing_fails_explicitly(change):
    with pytest.raises(ValueError):
        event_dashboard(load_catalog(), {"events": [election(**change)]}, AT)
