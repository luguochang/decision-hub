"""发布核验完整审核段链；受理不明恢复与只读核验均不新增提示。"""

import sqlite3
from contextlib import closing
from copy import deepcopy
from typing import cast

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.research import publish_inputs as publish_module
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.model_turn_models import ModelTurnExecution, canonical
from packages.core_v3.research.publish_inputs import load_publish_inputs
from packages.core_v3.research.review_models import ReviewDecision
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from .test_model_turn_support import SimulatedCrash
from .test_review_stage import review_runner
from .test_review_stage_support import ReviewHarness
from .test_review_stage_support import plan_harness as plan_harness
from .test_review_stage_support import review_harness as review_harness


@pytest.mark.parametrize("mode", ["observe", "replay"])
async def test_resumed_approval_proves_original_and_current_segments_without_new_prompt(
    review_harness: ReviewHarness,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    complete = ExecutionStore.complete
    if mode == "observe":
        value.backend.crash_after_user = True
    else:

        def crash(*args: object, **kwargs: object) -> None:
            raise SimulatedCrash

        monkeypatch.setattr(ExecutionStore, "complete", crash)
    with pytest.raises(SimulatedCrash):
        await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    if mode == "observe":
        value.backend.history[value.backend.pending_session].extend(value.backend.pending_frames)
    monkeypatch.setattr(ExecutionStore, "complete", complete)
    run = await review_runner(value, offline=mode == "replay").run_until("r1", ResearchStage.REVIEW)
    loaded = await load_publish_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=value.workspace,
        session_logs=env.logs,
    )
    assert loaded.review.verdict == "approve" and len(value.backend.prompts) == 1
    turns = cast(dict[str, JsonValue], run.checkpoint["model_turns"])
    assert cast(dict[str, JsonValue], turns["review:independent"])["mode"] == mode


@pytest.mark.parametrize("kind", ["intent", "outcome", "baseline", "native_snapshot"])
async def test_missing_review_original_is_not_rebuilt_from_approved_business_json(
    review_harness: ReviewHarness,
    kind: str,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    run = await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    turns = cast(dict[str, JsonValue], run.checkpoint["model_turns"])
    execution = ModelTurnExecution.model_validate_json(canonical(turns["review:independent"]))
    suffix, sequence = {
        "intent": (":model-turn-intent", 0),
        "outcome": (":dsh-outcomes", 0),
        "baseline": (":model-turn-baseline", 0),
        "native_snapshot": (":dsh-follow:0", 1),
    }[kind]
    with closing(sqlite3.connect(env.cassettes.db_path)) as db:
        row = db.execute(
            "SELECT content_sha256 FROM cassettes WHERE cassette_id=? AND sequence=?",
            (execution.cassette_id + suffix, sequence),
        ).fetchone()
    assert row is not None
    path = env.cassettes.directory / (str(row[0]) + ".json")
    path.unlink()
    before = list(value.backend.calls)
    with pytest.raises(CoreError):
        await load_publish_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=value.workspace,
            session_logs=env.logs,
        )
    assert not path.exists() and value.backend.calls == before
    current = env.runs.get_run("r1")
    assert current is not None and current.version == run.version


async def test_entire_old_approval_checkpoint_cannot_hide_new_completed_review_owner(
    review_harness: ReviewHarness,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    attempt = env.executions.begin(run)
    context = StageContext(env.executions, run, attempt.attempt_id)
    result = await review_runner(value).handlers[ResearchStage.REVIEW].execute(context)
    old = deepcopy(context.run.checkpoint)
    run = env.executions.complete(
        attempt.attempt_id,
        ResearchStage.EVIDENCE,
        result.checkpoint,
        context.run.version,
    )
    for stage in (ResearchStage.FORECAST, ResearchStage.PLAN, ResearchStage.REVIEW):
        run = env.runs.transition("r1", stage, run.checkpoint, run.version)
    run = await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    assert len(value.backend.prompts) == 2
    rollback = env.runs.save_checkpoint("r1", old, run.version)
    with pytest.raises(CoreError):
        await load_publish_inputs(
            rollback,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=value.workspace,
            session_logs=env.logs,
        )
    assert len(value.backend.prompts) == 2 and "report_id" not in rollback.checkpoint


@pytest.mark.parametrize("key", ["review", "model_turn_segments"])
async def test_authority_is_rechecked_after_native_approval_read(
    review_harness: ReviewHarness,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    run = await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    original = publish_module.verify_review_proof

    async def changed(*args: object, **kwargs: object) -> ReviewDecision:
        owner = env.executions.latest_attempt("r1", ResearchStage.REVIEW)
        assert owner is not None
        from packages.core_v3.research.model_turn_store import TurnStore
        from packages.core_v3.research.review_inputs import load_review_inputs

        inputs = await load_review_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=value.workspace,
            expected_stage=ResearchStage.PUBLISH,
        )
        decision = await original(
            run,
            inputs,
            env.cassettes,
            env.executions,
            TurnStore(env.cassettes, str(value.workspace.resolve()), "decision-hub-v3"),
            env.logs,
            owner,
        )
        checkpoint: dict[str, JsonValue] = {
            **run.checkpoint,
            key: {"changed_during_native_read": True},
        }
        env.runs.save_checkpoint("r1", checkpoint, run.version)
        return decision

    monkeypatch.setattr(publish_module, "verify_review_proof", changed)
    with pytest.raises(CoreError) as caught:
        await load_publish_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=value.workspace,
        )
    assert caught.value.context["reason"] == "publish_upstream_checkpoint_changed"


async def test_native_success_with_an_executing_review_owner_is_not_completed_approval(
    review_harness: ReviewHarness,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    owner = env.executions.begin(run)
    context = StageContext(env.executions, run, owner.attempt_id)
    await review_runner(value).handlers[ResearchStage.REVIEW].execute(context)
    run = env.runs.transition(
        "r1", ResearchStage.PUBLISH, context.run.checkpoint, context.run.version
    )
    with pytest.raises(CoreError) as caught:
        await load_publish_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=value.workspace,
        )
    assert caught.value.context["reason"] == "publish_review_not_completed"


async def test_current_observed_success_cannot_drop_its_original_send_segment(
    review_harness: ReviewHarness,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    value.backend.crash_after_user = True
    with pytest.raises(SimulatedCrash):
        await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    value.backend.history[value.backend.pending_session].extend(value.backend.pending_frames)
    run = await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    checkpoint = deepcopy(run.checkpoint)
    groups = cast(dict[str, JsonValue], checkpoint["model_turn_segments"])
    groups["review:independent"] = cast(list[JsonValue], groups["review:independent"])[1:]
    run = env.runs.save_checkpoint("r1", checkpoint, run.version)
    with pytest.raises(CoreError) as caught:
        await load_publish_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=value.workspace,
        )
    assert caught.value.context["reason"] == "publish_review_initial_segment_invalid"
    assert len(value.backend.prompts) == 1
