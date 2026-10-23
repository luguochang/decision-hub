"""已持久化请求恢复只能观察；已有坏业务回复只能本地回放重现。"""

import asyncio
import sqlite3
from contextlib import closing
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.dsh_outcomes import ReplayDshSession
from packages.core_v3.research.evidence_models import EvidenceExecution
from packages.core_v3.research.evidence_sources import canonical
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from .test_evidence import EvidenceEnvironment
from .test_evidence import environment as environment


async def test_unknown_prompt_acceptance_resumes_by_observation_without_repost(
    environment: EvidenceEnvironment,
) -> None:
    connection = environment.connection
    connection.fail_prompt = True
    with pytest.raises(CoreError) as caught:
        await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    assert caught.value.code is ErrorCode.DSH_SESSION_TIMEOUT
    failed = environment.store.get_run("r1")
    assert failed is not None and isinstance(failed.checkpoint["evidence_execution"], dict)
    intent = failed.checkpoint["evidence_execution"]["intent"]
    assert isinstance(intent, dict) and intent["request_id"] == connection.pending
    assert connection.pending is not None
    connection.emit(connection.pending)
    before = list(connection.calls)
    run = await environment.runner.resume_failed("r1", ResearchStage.EVIDENCE)
    assert run.stage is ResearchStage.FORECAST
    assert connection.calls[len(before) :] == ["follow"]
    assert connection.calls.count("session/prompt") == 1
    assert len(cast(list[JsonValue], run.checkpoint["evidence_segments"])) == 2


async def test_bad_recorded_business_reply_replays_offline_without_new_prompt(
    environment: EvidenceEnvironment,
) -> None:
    response: dict[str, JsonValue] = {"items": []}
    environment.connection.response = response
    with pytest.raises(CoreError) as caught:
        await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    assert caught.value.code is ErrorCode.EVIDENCE_INSUFFICIENT
    failed = environment.store.get_run("r1")
    assert failed is not None
    execution = failed.checkpoint["evidence_execution"]
    assert isinstance(execution, dict) and execution["turn_recorded"] is True
    before = list(environment.connection.calls)
    environment.connection.offline = True
    with pytest.raises(CoreError) as replayed:
        await environment.runner.resume_failed("r1", ResearchStage.EVIDENCE)
    assert replayed.value.code is caught.value.code
    assert environment.connection.calls == before
    assert len(environment.logs.read(environment.connection.session_id)) == 4


async def test_review_revision_reuses_session_and_appends_normal_prefix_growth(
    environment: EvidenceEnvironment,
) -> None:
    run = await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    first = run.checkpoint["evidence"]
    for stage in (ResearchStage.PLAN, ResearchStage.REVIEW, ResearchStage.EVIDENCE):
        run = environment.store.transition("r1", stage, run.checkpoint, run.version)
    run = await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    second = run.checkpoint["evidence"]
    assert isinstance(first, dict) and isinstance(second, dict)
    assert first["session_id"] == second["session_id"]
    assert first["request_id"] != second["request_id"]
    assert first["cassette_id"] != second["cassette_id"]
    assert len(environment.logs.read(environment.connection.session_id)) == 8
    assert environment.connection.calls.count("session/create") == 1
    assert environment.connection.calls.count("session/prompt") == 2


async def test_unknown_session_creation_never_becomes_a_completed_research(
    environment: EvidenceEnvironment,
) -> None:
    environment.connection.fail_create = True
    with pytest.raises(CoreError):
        await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    assert "session/prompt" not in environment.connection.calls
    before = list(environment.connection.calls)
    with pytest.raises(CoreError):
        await environment.runner.resume_failed("r1", ResearchStage.EVIDENCE)
    assert environment.connection.calls[len(before) :] == ["follow"]
    assert environment.connection.calls.count("session/create") == 1
    failed = environment.store.get_run("r1")
    assert failed is not None and "evidence" not in failed.checkpoint


async def test_cancelled_prompt_retains_intent_and_recorded_cancellation(
    environment: EvidenceEnvironment,
) -> None:
    environment.connection.cancel_prompt = True
    with pytest.raises(asyncio.CancelledError):
        await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    run = environment.store.get_run("r1")
    assert run is not None and run.state.value == "cancelled"
    execution = EvidenceExecution.model_validate_json(
        canonical(run.checkpoint["evidence_execution"])
    )
    with pytest.raises(asyncio.CancelledError):
        await ReplayDshSession(environment.cassette, execution.cassette_id).complete(
            execution.intent,
            send=True,
        )


async def test_copied_foreign_execution_cannot_publish_evidence_for_another_run(
    environment: EvidenceEnvironment,
) -> None:
    first = await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    environment.store.create_run("r2", first.symbol, first.horizon, first.as_of)
    second = await environment.runner.run_until("r2", ResearchStage.PREPARE)
    checkpoint = {
        **second.checkpoint,
        "evidence_execution": first.checkpoint["evidence_execution"],
        "evidence_session": first.checkpoint["evidence_session"],
    }
    second = environment.store.save_checkpoint("r2", checkpoint, second.version)
    ExecutionStore(environment.store).begin(second)
    environment.connection.offline = True
    with pytest.raises(CoreError) as caught:
        await environment.runner.run_until("r2", ResearchStage.EVIDENCE)
    assert caught.value.code is ErrorCode.EVIDENCE_INSUFFICIENT
    rejected = environment.store.get_run("r2")
    assert rejected is not None and "evidence" not in rejected.checkpoint


async def test_crash_before_new_round_intent_cannot_replay_previous_round_as_revision(
    environment: EvidenceEnvironment,
) -> None:
    run = await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    for stage in (ResearchStage.PLAN, ResearchStage.REVIEW, ResearchStage.EVIDENCE):
        run = environment.store.transition("r1", stage, run.checkpoint, run.version)
    ExecutionStore(environment.store).begin(run)
    revised = await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    first = cast(dict[str, JsonValue], run.checkpoint["evidence"])
    second = cast(dict[str, JsonValue], revised.checkpoint["evidence"])
    assert second["request_id"] != first["request_id"]
    assert environment.connection.calls.count("session/prompt") == 2


@pytest.mark.parametrize("field", ["prepared_sha256", "cassette_id", "prompt_text"])
async def test_changed_saved_execution_is_rejected_before_replay_or_network(
    environment: EvidenceEnvironment,
    field: str,
) -> None:
    run = await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    for stage in (ResearchStage.PLAN, ResearchStage.REVIEW, ResearchStage.EVIDENCE):
        run = environment.store.transition("r1", stage, run.checkpoint, run.version)
    execution = cast(dict[str, JsonValue], run.checkpoint["evidence_execution"])
    if field == "prompt_text":
        intent = cast(dict[str, JsonValue], execution["intent"])
        intent["text"] = "foreign prompt"
    else:
        execution[field] = "0" * 64
    run = environment.store.save_checkpoint("r1", run.checkpoint, run.version)
    ExecutionStore(environment.store).begin(run)
    environment.connection.offline = True
    with pytest.raises(CoreError) as caught:
        await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    assert caught.value.context["reason"] == "saved_execution_identity_mismatch"


async def test_cyclic_attempt_lineage_is_rejected_before_reusing_old_result(
    environment: EvidenceEnvironment,
) -> None:
    run = await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    for stage in (ResearchStage.PLAN, ResearchStage.REVIEW, ResearchStage.EVIDENCE):
        run = environment.store.transition("r1", stage, run.checkpoint, run.version)
    orphan = ExecutionStore(environment.store).begin(run)
    with closing(sqlite3.connect(environment.store.db_path)) as connection, connection:
        connection.execute("DROP TRIGGER research_attempts_freeze_identity")
        connection.execute(
            "UPDATE research_stage_attempts SET previous_attempt_id = ? WHERE attempt_id = ?",
            (orphan.attempt_id, orphan.attempt_id),
        )
    environment.connection.offline = True
    with pytest.raises(CoreError) as caught:
        await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    assert caught.value.context["reason"] == "attempt_lineage_cycle"
