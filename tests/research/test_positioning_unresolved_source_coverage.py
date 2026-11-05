"""Listed source gaps prevent a complete audit without fabricating event facts."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from packages.kernel.decision_hub_kernel.application.positioning_event_catalog import CatalogEntry
from packages.kernel.decision_hub_kernel.application.positioning_event_coverage import (
    audit_coverage,
)

AT = datetime(2026, 11, 6, 0, tzinfo=UTC)
GAP_ID = "official-stage-unverified:fomc:2026-12-09:announcement"
UNRESOLVED = "coverage_source_requirement_unresolved:" + GAP_ID
URL = "https://www.federalreserve.gov/newsevents/2026-december.htm"


def fixture() -> tuple[list[CatalogEntry], list[dict[str, Any]], dict[str, Any]]:
    catalog = [
        CatalogEntry(
            family="fomc",
            title="FOMC",
            publisher="Federal Reserve",
            frequency="scheduled",
            beijing_time="unknown",
            requested_grade="S",
            source_url=URL,
        )
    ]
    events = [
        dict(
            event_key="fomc:2026-12-08:meeting",
            family="fomc",
            phase="policy_meeting",
            time_precision="date",
            scheduled_date="2026-12-08",
            scheduled_end_date="2026-12-09",
            jurisdiction="US",
            known_at=AT.isoformat(),
            source_url=URL,
        ),
        dict(
            event_key="fomc:2026-12-09:press_conference",
            family="fomc",
            phase="press_conference",
            time_precision="date",
            scheduled_date="2026-12-09",
            jurisdiction="US",
            known_at=AT.isoformat(),
            source_url=URL,
        ),
    ]
    manifest = dict(
        schema_version="event-coverage.v1",
        known_at=AT.isoformat(),
        review_window={"start": "2026-11-01", "end": "2026-12-31"},
        required_events=events,
        review_domains=[
            dict(
                domain=name,
                status="reviewed",
                source_url=URL,
                checked_at=AT.isoformat(),
                expires_at=(AT + timedelta(days=7)).isoformat(),
            )
            for name in ("macro", "political", "earnings", "crypto")
        ],
    )
    return catalog, events, manifest


def gap(**overrides: Any) -> dict[str, Any]:
    return (
        dict(
            gap_id=GAP_ID,
            family="fomc",
            stage_to_verify="announcement/decision/statement",
            status="not_verified",
            source_url=URL,
            source_sha256="a" * 64,
            reason="Private English source prose must not reach API reasons.",
            goal_requirement_preserved=True,
        )
        | overrides
    )


def audit(**changes: Any) -> dict[str, Any]:
    catalog, events, manifest = fixture()
    return audit_coverage(catalog, events, manifest | changes, AT)


def test_reviewed_domains_and_matching_meeting_and_conference_cannot_clear_source_gap():
    result = audit(unresolved_source_requirements=[gap()])
    assert result["missing_event_keys"] == []
    assert result["unregistered_families"] == []
    assert result["unreviewed_or_stale_sources"] == []
    assert result["status"] == "incomplete"
    assert result["reasons"] == [UNRESOLVED]


@pytest.mark.parametrize("status", ["verified", "resolved", "reviewed", None])
def test_a_status_label_cannot_clear_a_requirement_still_listed_as_unresolved(status: Any):
    assert audit(unresolved_source_requirements=[gap(status=status)])["reasons"] == [UNRESOLVED]
    assert audit(unresolved_source_requirements=[gap(status=status)])["status"] == "incomplete"


def test_absent_and_empty_unresolved_requirements_keep_existing_verified_semantics():
    assert audit()["status"] == "verified"
    assert audit(unresolved_source_requirements=[])["status"] == "verified"
    assert audit()["reasons"] == []


@pytest.mark.parametrize("value", [None, {}, "untrusted source prose", 1, [None], ["gap"], [{}]])
def test_malformed_unresolved_requirements_fail_closed_without_echoing_input(value: Any):
    result = audit(unresolved_source_requirements=value)
    assert result["status"] == "incomplete"
    assert result["reasons"] == ["coverage_source_requirement_invalid"]


@pytest.mark.parametrize(
    "identifier",
    [None, 12, [], "", " ", "a:b\nsecret", "<script>", "private source prose", "a::b", "x" * 201],
)
def test_invalid_gap_ids_fail_closed_without_exposing_source_text(identifier: Any):
    result = audit(unresolved_source_requirements=[gap(gap_id=identifier)])
    assert result["status"] == "incomplete"
    assert result["reasons"] == ["coverage_source_requirement_invalid"]


def test_other_safe_source_gap_ids_remain_unresolved_and_duplicate_reasons_are_stable():
    other = gap(gap_id="official-source-unverified:pce:2026-12-23:release")
    result = audit(unresolved_source_requirements=[other, gap(), other, gap()])
    assert result["status"] == "incomplete"
    assert result["reasons"] == [
        "coverage_source_requirement_unresolved:official-source-unverified:pce:2026-12-23:release",
        UNRESOLVED,
    ]


def test_future_row_known_at_keeps_the_audit_incomplete_without_projecting_its_identity():
    future = gap(known_at=(AT + timedelta(seconds=1)).isoformat())
    result = audit(unresolved_source_requirements=[future])
    assert result["status"] == "incomplete"
    assert result["reasons"] == ["coverage_source_requirement_not_known_at_cutoff"]
    assert GAP_ID not in str(result)


def test_row_known_at_at_the_cutoff_and_before_it_can_expose_the_gap_id():
    for point in (AT, AT - timedelta(seconds=1)):
        assert audit(unresolved_source_requirements=[gap(known_at=point.isoformat())])[
            "reasons"
        ] == [UNRESOLVED]


@pytest.mark.parametrize("known", [None, 3, "invalid", "2026-11-05T00:00:00"])
def test_invalid_optional_row_known_at_fails_closed(known: Any):
    result = audit(unresolved_source_requirements=[gap(known_at=known)])
    assert result["status"] == "incomplete"
    assert result["reasons"] == ["coverage_source_requirement_invalid"]


def test_future_manifest_does_not_expose_its_unresolved_source_requirements():
    result = audit(
        known_at=(AT + timedelta(seconds=1)).isoformat(), unresolved_source_requirements=[gap()]
    )
    assert result["status"] == "unavailable"
    assert result["manifest_as_of"] is None
    assert result["reasons"] == ["coverage_manifest_not_known_at_cutoff"]
    assert GAP_ID not in str(result)


def test_source_gaps_preserve_other_coverage_failures_and_do_not_change_event_facts():
    catalog, events, manifest = fixture()
    original = str(events)
    manifest["required_events"] = events + [events[0] | {"event_key": "missing:event"}]
    manifest["review_domains"][0]["source_url"] = "http://untrusted.example/"
    result = audit_coverage(
        catalog,
        events,
        manifest
        | {
            "unresolved_source_requirements": [gap()],
        },
        AT,
    )
    assert result["status"] == "incomplete"
    assert result["missing_event_keys"] == ["missing:event"]
    assert result["unreviewed_or_stale_sources"] == ["macro"]
    assert result["reasons"] == [UNRESOLVED]
    assert str(events) == original
