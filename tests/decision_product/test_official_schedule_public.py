"""Public regressions for expected schedules, immutable PIT and native binding."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from packages.kernel.decision_hub_kernel.application.official_schedule_original import (
    OfficialScheduleNotKnownAtCutoff,
    read_official_schedule_original_in_session,
)
from packages.kernel.decision_hub_kernel.persistence.db import SourcePollAttemptRecord

from .official_schedule_cases import calendar_revision, corrupt_calendar
from .official_schedule_support import OfficialScheduleCase
from .official_schedule_support import official_schedule_case as official_schedule_case


@pytest.mark.asyncio
async def test_fomc_originals_produce_expected_stages_without_actual_or_sep(
    official_schedule_case: OfficialScheduleCase,
) -> None:
    case = official_schedule_case
    await case.poll("fed-calendar")
    await case.poll("fomc-stage-policy")
    agenda = case.agenda()
    entries = [entry for entry in agenda.entries if entry.family == "fomc"]
    assert [(entry.stage_id, entry.scheduled_at) for entry in entries] == [
        ("policy_statement", datetime(2026, 10, 28, 18, tzinfo=UTC)),
        ("press_conference", datetime(2026, 10, 28, 18, 30, tzinfo=UTC)),
    ]
    assert entries[0].event_id == entries[1].event_id
    proof = json.loads(entries[0].original_json)
    assert proof["schedule"]["calendar_time_precision"] == "date"
    assert all(stage["publication_status"] == "expected" for stage in proof["schedule"]["stages"])
    assert proof["financial_qualified"] is False and proof["execution_authorized"] is False
    assert all(len(entry.dependency_refs) == 2 for entry in entries)
    assert case.reopen(agenda).model_dump_json() == agenda.model_dump_json()


@pytest.mark.asyncio
@pytest.mark.parametrize("has_old_policy", [False, True])
async def test_inflight_policy_does_not_rewrite_old_agenda_or_hide_old_policy(
    official_schedule_case: OfficialScheduleCase,
    has_old_policy: bool,
) -> None:
    case = official_schedule_case
    await case.poll("fed-calendar")
    if has_old_policy:
        await case.poll("fomc-stage-policy")
    cutoff = case.now() + timedelta(seconds=1)
    saved = case.agenda(cutoff)
    assert any(
        e.stage_id == ("policy_statement" if has_old_policy else "meeting_date")
        for e in saved.entries
    )
    case.crossing_source, case.crossing_hint = "fomc-stage-policy", "fomc-stage-policy:2026"
    case.cutoff = cutoff
    await case.poll("fomc-stage-policy")
    assert case.running_agenda is not None
    assert case.running_agenda.model_dump_json() == saved.model_dump_json()
    assert case.reopen(saved).model_dump_json() == saved.model_dump_json()


@pytest.mark.asyncio
async def test_calendar_inflight_revision_preserves_old_wire_and_new_cutoff_uses_revision(
    official_schedule_case: OfficialScheduleCase,
) -> None:
    case = official_schedule_case
    revision = await calendar_revision(case)
    assert case.running_agenda is not None
    assert case.running_agenda.model_dump_json() == revision.before.model_dump_json()
    assert case.reopen(revision.before).model_dump_json() == revision.before.model_dump_json()
    actual = next(entry for entry in case.agenda().entries if entry.family == "fomc")
    assert actual.event_id == revision.new_event_id
    assert actual.source_ref != revision.before.entries[0].source_ref


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["archive", "parent", "duplicate", "vintage"])
async def test_bad_native_binding_is_not_not_known_and_never_falls_back(
    official_schedule_case: OfficialScheduleCase,
    kind: str,
) -> None:
    case = official_schedule_case
    revision = await calendar_revision(case)
    corrupt_calendar(case, revision, kind)
    for cutoff in (revision.cutoff, case.now()):
        with case.database.session() as session, pytest.raises(ValueError) as failure:
            read_official_schedule_original_in_session(
                session,
                revision.new_observation_id,
                archive=case.archive,
                cutoff_at=cutoff,
            )
        assert not isinstance(failure.value, OfficialScheduleNotKnownAtCutoff)
    assert not any(entry.family == "fomc" for entry in case.agenda().entries)


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["running", "late_completed"])
@pytest.mark.parametrize("error_code", ["synthetic-parent-error", ""])
async def test_parent_error_requires_exact_none_only_for_not_known_exemption(
    official_schedule_case: OfficialScheduleCase,
    phase: str,
    error_code: str,
) -> None:
    case = official_schedule_case
    case.inject_parent_error, case.parent_error = phase == "running", error_code
    revision = await calendar_revision(case)
    if phase == "running":
        assert case.running_agenda is not None
        agenda = case.running_agenda
    else:
        with case.database.session() as session:
            parent = session.get(SourcePollAttemptRecord, revision.attempt_id)
            assert parent is not None
            parent.error_code = error_code
        agenda = case.agenda(revision.cutoff)
    assert not any(entry.family == "fomc" for entry in agenda.entries)
    assert "schedule_original_invalid" in next(
        c.reason_codes for c in agenda.coverage if c.family == "fomc"
    )


@pytest.mark.asyncio
async def test_pce_exact_schedule_and_legacy_nfp_date_only_both_reopen(
    official_schedule_case: OfficialScheduleCase,
) -> None:
    case = official_schedule_case
    await case.poll("bea-calendar")
    await case.poll("bls-calendar")
    agenda = case.agenda(end=datetime(2026, 11, 7, tzinfo=UTC))
    pce = next(entry for entry in agenda.entries if entry.family == "pce")
    nfp = next(entry for entry in agenda.entries if entry.family == "nfp")
    assert pce.scheduled_at == datetime(2026, 10, 29, 12, 30, tzinfo=UTC)
    assert pce.time_precision == "exact" and pce.stage_id == "release"
    assert nfp.scheduled_at is None and nfp.time_precision == "date"
    assert next(c.status for c in agenda.coverage if c.family == "nfp") == "available"
    assert "pce_actual_prior_consensus_and_family_scenario_not_bound" in next(
        c.reason_codes for c in agenda.coverage if c.family == "pce"
    )
    assert case.reopen(agenda).model_dump_json() == agenda.model_dump_json()
