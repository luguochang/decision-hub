"""审核核验不能补写缺失原件，也不能跨越并发替换的阶段输入。"""

import sqlite3
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.plan_inputs import VerifiedPlanInputs
from packages.core_v3.forecast.planner import build_plan
from packages.core_v3.research import review_inputs as review_module
from packages.core_v3.research.model_turn_models import ModelTurnExecution, canonical
from packages.core_v3.research.review_inputs import load_review_inputs
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from ..forecast.test_plan_inputs_support import plan_harness as plan_harness
from .test_forecast_support import ForecastHarness
from .test_review_inputs import ready


@pytest.mark.parametrize("original", ["cost", "training", "intent", "outcome"])
async def test_missing_upstream_original_cannot_be_recreated_from_valid_plan_json(
    plan_harness: ForecastHarness,
    tmp_path: Path,
    original: str,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await ready(value, tmp_path)
    if original in ("cost", "training"):
        reference = cast(
            dict[str, JsonValue],
            run.checkpoint["plan_cost_inputs" if original == "cost" else "base_rate_inputs"],
        )
        digest = reference["manifest_sha256"]
        assert isinstance(digest, str)
        path = env.artifacts.directory / digest
    else:
        turns = cast(dict[str, JsonValue], run.checkpoint["model_turns"])
        execution = ModelTurnExecution.model_validate_json(canonical(turns["forecast:macro"]))
        kind = ":model-turn-intent" if original == "intent" else ":dsh-outcomes"
        with closing(sqlite3.connect(env.cassettes.db_path)) as db:
            row = db.execute(
                "SELECT content_sha256 FROM cassettes WHERE cassette_id=? AND sequence=0",
                (execution.cassette_id + kind,),
            ).fetchone()
        path = env.cassettes.directory / (str(row[0]) + ".json")
    path.unlink()
    calls = list(value.backend.calls)
    with pytest.raises(CoreError):
        await load_review_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
            session_logs=env.logs,
        )
    assert not path.exists() and value.backend.calls == calls
    actual = env.runs.get_run("r1")
    assert actual is not None and actual.version == run.version


@pytest.mark.parametrize("status", ["executing", "failed"])
async def test_latest_plan_attempt_must_be_completed(
    plan_harness: ForecastHarness,
    tmp_path: Path,
    status: str,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await ready(value, tmp_path)
    for stage in (ResearchStage.EVIDENCE, ResearchStage.FORECAST, ResearchStage.PLAN):
        run = env.runs.transition("r1", stage, run.checkpoint, run.version)
    owner = env.executions.begin(run)
    if status == "failed":
        run = env.executions.terminate(
            owner.attempt_id,
            CoreError(ErrorCode.STAGE_TRANSITION_INVALID, "合成失败"),
            run.version,
        )
        run = env.runs.resume_failed("r1", run.version)
    run = env.runs.transition("r1", ResearchStage.REVIEW, run.checkpoint, run.version)
    with pytest.raises(CoreError) as caught:
        await load_review_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
        )
    assert caught.value.context["reason"] == "review_plan_not_completed"


@pytest.mark.parametrize("key", ["plan", "prepared", "model_turn_segments"])
async def test_authority_is_checked_again_after_reading_all_native_originals(
    plan_harness: ForecastHarness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await ready(value, tmp_path)
    original = review_module.load_plan_inputs

    async def changed(*args: object, **kwargs: object) -> VerifiedPlanInputs:
        parents = await original(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
            expected_stage=ResearchStage.REVIEW,
        )
        checkpoint = deepcopy(run.checkpoint)
        checkpoint[key] = {"changed_during_verification": True}
        env.runs.save_checkpoint("r1", checkpoint, run.version)
        return parents

    monkeypatch.setattr(review_module, "load_plan_inputs", changed)
    with pytest.raises(CoreError) as caught:
        await load_review_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
        )
    assert caught.value.context["reason"] == "review_upstream_checkpoint_changed"


async def test_default_stage_and_explicit_stage_cannot_authorize_a_stale_object(
    plan_harness: ForecastHarness,
    tmp_path: Path,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await ready(value, tmp_path)
    for selected, expected in (
        (replace(run, stage=ResearchStage.PUBLISH), ResearchStage.PUBLISH),
        (run, ResearchStage.PLAN),
    ):
        with pytest.raises(CoreError):
            await load_review_inputs(
                selected,
                env.features,
                env.artifacts,
                env.cassettes,
                env.executions,
                workspace_path=tmp_path,
                expected_stage=expected,
            )


async def test_a_missing_plan_owner_is_not_inferred_from_existing_plan_json(
    plan_harness: ForecastHarness,
    tmp_path: Path,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await value.runner.run_until("r1", ResearchStage.FORECAST)
    from packages.core_v3.forecast.plan_inputs import load_plan_inputs

    parents = await load_plan_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=tmp_path,
    )
    checkpoint = {
        **run.checkpoint,
        "plan": cast(
            JsonValue,
            build_plan(
                parents.inputs,
                parents.forecast,
                parents.costs,
            ).model_dump(mode="json"),
        ),
    }
    run = env.runs.transition("r1", ResearchStage.REVIEW, checkpoint, run.version)
    with pytest.raises(CoreError) as caught:
        await load_review_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
        )
    assert caught.value.context["reason"] == "review_plan_not_completed"


async def test_self_consistent_business_plan_still_must_match_frozen_cost_originals(
    plan_harness: ForecastHarness,
    tmp_path: Path,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await ready(value, tmp_path)
    parents = await review_module.load_plan_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=tmp_path,
        expected_stage=ResearchStage.REVIEW,
    )
    changed_policy = parents.costs.policy.model_copy(update={"taker_entry_rate": "0.1"})
    changed = parents.costs.model_copy(update={"policy": changed_policy})
    false_plan = build_plan(parents.inputs, parents.forecast, changed)
    run = env.runs.save_checkpoint(
        "r1",
        {**run.checkpoint, "plan": cast(JsonValue, false_plan.model_dump(mode="json"))},
        run.version,
    )
    with pytest.raises(CoreError) as caught:
        await load_review_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
        )
    assert caught.value.context["reason"] == "review_plan_derivation_mismatch"
