"""Real newly received Fed bytes; mutations below are synthetic unit counterexamples."""

from __future__ import annotations

import dataclasses
import hashlib
import importlib.util
import json
import sys
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/fomc_stage_original"
SOURCE = ROOT / "packages/kernel/decision_hub_kernel/ports/fomc_stage.py"


def candidate() -> Any:
    assert SOURCE.is_file(), "FOMC date-only adapter has no source-backed stage projection"
    name = "candidate_fomc_stage_original"
    spec = importlib.util.spec_from_file_location(name, SOURCE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    assert module.__file__ is not None
    assert Path(module.__file__).resolve() == SOURCE
    return module


def original(module: Any, name: str) -> Any:
    return module.FomcHttpOriginal(
        body=(FIXTURES / (name + ".html")).read_bytes(),
        receipt=(FIXTURES / (name + ".http.json")).read_bytes(),
    )


def received(value: Any) -> datetime:
    return datetime.fromisoformat(json.loads(value.receipt)["received_at"])


def revision(module: Any, value: Any, body: bytes | None = None, **changes: Any) -> Any:
    data = json.loads(value.receipt)
    if body is not None:
        data.update(
            body_sha256=hashlib.sha256(body).hexdigest(),
            body_bytes=len(body),
            wire_sha256=hashlib.sha256(body).hexdigest(),
            wire_bytes=len(body),
        )
    data.update(changes, synthetic_unit_revision=True)
    return module.FomcHttpOriginal(
        body=body if body is not None else value.body, receipt=json.dumps(data).encode()
    )


def inputs(module: Any) -> tuple[Any, Any, datetime]:
    calendar, policy = original(module, "meeting-calendar"), original(module, "2026-time-rule")
    return calendar, policy, max(received(calendar), received(policy)) + timedelta(seconds=1)


def derive(module: Any, *, when: date = date(2026, 10, 28)) -> Any:
    calendar, policy, at = inputs(module)
    return module.derive_fomc_stage_schedule(calendar, policy, meeting_date=when, as_of=at)


def test_nearest_regular_meeting_has_dual_original_derived_schedule_without_upgrading_calendar(
    pytestconfig: pytest.Config,
):
    from packages.source_adapters.official_feeds import html_calendar

    assert html_calendar.__file__ is not None
    assert (
        Path(html_calendar.__file__).resolve()
        == (
            pytestconfig.rootpath / "packages/source_adapters/official_feeds/html_calendar.py"
        ).resolve()
    )
    dates = html_calendar.parse_official_schedule_html(
        (FIXTURES / "meeting-calendar.html").read_text(encoding="utf-8"),
        source_id="fed-calendar",
        family="fomc",
        event_title="Federal Open Market Committee meeting",
    )
    assert any(stamp.date() == date(2026, 10, 28) and stamp.hour == 0 for _, stamp, _ in dates)
    module = candidate()
    result = derive(module)
    assert result.calendar_time_precision == "date" and result.meeting_date == date(2026, 10, 28)
    assert result.status == "derived_schedule"
    assert [(s.stage_id, s.scheduled_at) for s in result.stages] == [
        ("policy_statement", datetime(2026, 10, 28, 18, tzinfo=UTC)),
        ("press_conference", datetime(2026, 10, 28, 18, 30, tzinfo=UTC)),
    ]
    assert all(
        s.basis == "official_date_and_policy_rule" and s.publication_status == "expected"
        for s in result.stages
    )
    assert all(len(s.source_refs) == 2 for s in result.stages)
    assert result.known_at == received(original(module, "2026-time-rule"))
    _, _, at = inputs(module)
    assert len(module.stages_in_window(result, at, at + timedelta(hours=72))) == 2


def test_explicit_next_january_scope_uses_winter_ET_not_a_fixed_offset():
    result = derive(candidate(), when=date(2027, 1, 27))
    assert [s.scheduled_at for s in result.stages] == [
        datetime(2027, 1, 27, 19, tzinfo=UTC),
        datetime(2027, 1, 27, 19, 30, tzinfo=UTC),
    ]


def test_missing_policy_keeps_the_original_meeting_date_only():
    module = candidate()
    calendar, _, at = inputs(module)
    result = module.derive_fomc_stage_schedule(
        calendar, None, meeting_date=date(2026, 10, 28), as_of=at
    )
    assert result.status == "date_only" and result.stages == ()
    assert result.calendar_time_precision == "date" and result.reason_codes == (
        "policy_original_unavailable",
    )


@pytest.mark.parametrize("marker", ["cancelled", "unscheduled", "notational vote"])
def test_rule_never_creates_stages_for_cancelled_or_nonregular_source_rows(marker: str):
    module = candidate()
    calendar, policy, at = inputs(module)
    soup = BeautifulSoup(calendar.body, "html.parser")
    panel = next(
        p
        for p in soup.select(".panel")
        if (heading := p.select_one(".panel-heading")) is not None
        and "2026 FOMC Meetings" in heading.get_text()
    )
    row = next(
        r
        for r in panel.select(".fomc-meeting")
        if (month := r.select_one(".fomc-meeting__month")) is not None
        and month.get_text(strip=True) == "October"
    )
    row.append(" " + marker)
    changed = revision(module, calendar, str(soup).encode())
    result = module.derive_fomc_stage_schedule(
        changed, policy, meeting_date=date(2026, 10, 28), as_of=at
    )
    assert result.status == "date_only" and result.stages == ()
    assert "meeting_not_regular_or_cancelled" in result.reason_codes


def test_removed_latest_meeting_does_not_keep_an_old_scheduled_stage():
    module = candidate()
    calendar, policy, at = inputs(module)
    soup = BeautifulSoup(calendar.body, "html.parser")
    panel = next(
        p
        for p in soup.select(".panel")
        if (heading := p.select_one(".panel-heading")) is not None
        and "2026 FOMC Meetings" in heading.get_text()
    )
    next(
        r
        for r in panel.select(".fomc-meeting")
        if (month := r.select_one(".fomc-meeting__month")) is not None
        and month.get_text(strip=True) == "October"
    ).decompose()
    result = module.derive_fomc_stage_schedule(
        revision(module, calendar, str(soup).encode()),
        policy,
        meeting_date=date(2026, 10, 28),
        as_of=at,
    )
    assert (
        result.status == "not_in_calendar" and result.stages == () and result.meeting_date is None
    )


@pytest.mark.parametrize("duplicate_note", [" Cancelled meeting.", ""])
def test_all_same_date_rows_must_have_unique_regular_status(duplicate_note: str):
    module = candidate()
    calendar, policy, at = inputs(module)
    soup = BeautifulSoup(calendar.body, "html.parser")
    panel = next(
        p
        for p in soup.select(".panel")
        if (heading := p.select_one(".panel-heading")) is not None
        and "2026 FOMC Meetings" in heading.get_text()
    )
    regular = next(
        r
        for r in panel.select(".fomc-meeting")
        if (month := r.select_one(".fomc-meeting__month")) is not None
        and month.get_text(strip=True) == "October"
    )
    duplicate = deepcopy(regular)
    duplicate.append(duplicate_note)
    regular.insert_after(duplicate)
    result = module.derive_fomc_stage_schedule(
        revision(module, calendar, str(soup).encode()),
        policy,
        meeting_date=date(2026, 10, 28),
        as_of=at,
    )
    assert result.meeting_date == date(2026, 10, 28)
    assert result.status == "date_only" and result.stages == ()
    assert result.reason_codes == ("meeting_not_regular_or_cancelled",)


@pytest.mark.parametrize(
    "change", [{"url": "https://example.com/fed"}, {"http_status": 503}, {"TLS_verified": False}]
)
def test_wrong_origin_or_unsuccessful_original_cannot_supply_times(change: dict[str, Any]):
    module = candidate()
    calendar, policy, at = inputs(module)
    with pytest.raises(ValueError, match="fomc_http_original_invalid"):
        module.derive_fomc_stage_schedule(
            calendar, revision(module, policy, **change), meeting_date=date(2026, 10, 28), as_of=at
        )


def test_changed_body_without_new_original_hash_is_rejected():
    module = candidate()
    calendar, policy, at = inputs(module)
    with pytest.raises(ValueError, match="fomc_http_original_invalid"):
        module.derive_fomc_stage_schedule(
            calendar,
            dataclasses.replace(policy, body=policy.body + b"x"),
            meeting_date=date(2026, 10, 28),
            as_of=at,
        )


def test_new_receipt_is_new_known_at_and_never_backdated_to_2024_publication():
    module = candidate()
    calendar, policy, _ = inputs(module)
    result = module.derive_fomc_stage_schedule(
        calendar,
        policy,
        meeting_date=date(2026, 10, 28),
        as_of=received(policy) - timedelta(microseconds=1),
    )
    assert result.status == "date_only" and result.reason_codes == ("policy_not_known_at_cutoff",)
    with pytest.raises(ValueError, match="fomc_calendar_not_known_at_cutoff"):
        module.derive_fomc_stage_schedule(
            calendar,
            policy,
            meeting_date=date(2026, 10, 28),
            as_of=received(calendar) - timedelta(microseconds=1),
        )


def test_new_official_rule_bytes_change_schedule_and_ref_instead_of_using_a_cache():
    module = candidate()
    calendar, policy, at = inputs(module)
    changed = revision(
        module,
        policy,
        policy.body.replace(b"at 2 p.m. Eastern Time", b"at 1 p.m. Eastern Time").replace(
            b"at 2:30 p.m. Eastern Time", b"at 1:30 p.m. Eastern Time"
        ),
    )
    result = module.derive_fomc_stage_schedule(
        calendar, changed, meeting_date=date(2026, 10, 28), as_of=at
    )
    assert [s.scheduled_at.hour for s in result.stages] == [17, 17]
    assert result.payload_hash != derive(module).payload_hash
    assert result.stages[0].source_refs[1] != derive(module).stages[0].source_refs[1]


@pytest.mark.parametrize(
    "old,new",
    [
        (b"each regularly scheduled meeting", b"some meetings"),
        (b"at 2 p.m. Eastern Time", b"at 3 p.m. Eastern Time"),
    ],
)
def test_missing_scope_or_conflicting_stage_order_keeps_date_only(old: bytes, new: bytes):
    module = candidate()
    calendar, policy, at = inputs(module)
    result = module.derive_fomc_stage_schedule(
        calendar,
        revision(module, policy, policy.body.replace(old, new)),
        meeting_date=date(2026, 10, 28),
        as_of=at,
    )
    assert result.status == "date_only" and result.stages == ()


def test_multiple_conflicting_policy_rules_cannot_choose_the_first_time():
    module = candidate()
    calendar, policy, at = inputs(module)
    soup = BeautifulSoup(policy.body, "html.parser")
    article = soup.select_one("#article")
    assert article is not None
    article.append(
        " policy statement at 1 p.m. Eastern Time on the second day of each regularly "
        "scheduled meeting, and the Chair holds a news conference at 1:30 p.m. "
        "Eastern Time the same day"
    )
    result = module.derive_fomc_stage_schedule(
        calendar,
        revision(module, policy, str(soup).encode()),
        meeting_date=date(2026, 10, 28),
        as_of=at,
    )
    assert result.status == "date_only" and result.stages == ()
    assert result.reason_codes == ("policy_rule_unavailable_or_conflicting",)


def test_current_calendar_date_without_policy_year_list_coverage_stays_date_only():
    module = candidate()
    calendar, policy, at = inputs(module)
    soup = BeautifulSoup(policy.body, "html.parser")
    article = soup.select_one("#article")
    assert article is not None
    next(row for row in article.select("li") if "October 27" in row.get_text()).decompose()
    result = module.derive_fomc_stage_schedule(
        calendar,
        revision(module, policy, str(soup).encode()),
        meeting_date=date(2026, 10, 28),
        as_of=at,
    )
    assert result.status == "date_only" and result.stages == ()
    assert result.reason_codes == ("meeting_not_covered_by_policy",)


def test_payload_and_refs_are_immutable_and_window_uses_original_open_closed_boundary():
    module = candidate()
    result = derive(module)
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.stages[0].basis = "actual"
    first, second = [s.scheduled_at for s in result.stages]
    assert module.stages_in_window(result, first, second) == (result.stages[1],)
    with pytest.raises(ValueError, match="fomc_timezone_required"):
        module.stages_in_window(result, datetime(2026, 10, 28), second)
    assert all(s.stage_id != "sep" for s in result.stages)
