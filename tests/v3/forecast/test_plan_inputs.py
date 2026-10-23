"""PLAN 必须先核验冻结预测原件，未知成本不能伪装成可用观望。"""

from copy import deepcopy
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.plan_inputs import load_plan_inputs
from packages.core_v3.research.state_machine import JsonValue, ResearchRun, ResearchStage

from ..research.test_forecast_rounds import complete_then_new_evidence
from ..research.test_forecast_support import make_harness
from .test_inputs import ForecastEnvironment
from .test_inputs import forecast_environment as forecast_environment


async def test_missing_cost_inputs_fail_without_modifying_verified_forecast(
    forecast_environment: ForecastEnvironment, tmp_path: Path
) -> None:
    env = forecast_environment
    harness = make_harness(env, tmp_path)
    run = await harness.runner.run_until("r1", ResearchStage.FORECAST)
    before = deepcopy(run.checkpoint)
    calls = list(harness.backend.calls)
    with pytest.raises(CoreError) as caught:
        await load_plan_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
            session_logs=env.logs,
        )
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND
    current = env.runs.get_run("r1")
    assert current is not None and current.stage is ResearchStage.PLAN
    assert current.checkpoint == before and current.version == run.version
    assert harness.backend.calls == calls


def corrupt(checkpoint: dict[str, JsonValue], target: str) -> None:
    marker = cast(dict[str, JsonValue], checkpoint["forecast_round"])
    turns = cast(dict[str, JsonValue], checkpoint["model_turns"])
    segments = cast(dict[str, JsonValue], checkpoint["model_turn_segments"])
    current = cast(dict[str, JsonValue], turns["forecast:macro"])
    if target == "round_owner":
        marker["attempt_id"] = "foreign"
    elif target == "round_input":
        marker["input_sha256"] = "0" * 64
    elif target == "round_upstream":
        marker["upstream_sha256"] = {}
    elif target in ("turn_owner", "turn_prompt", "turn_input"):
        if target == "turn_owner":
            current["attempt_id"] = "foreign"
        elif target == "turn_prompt":
            cast(dict[str, JsonValue], current["intent"])["text"] = "forged prompt"
        else:
            cast(dict[str, JsonValue], current["input_manifest"])["injected"] = True
        cast(list[JsonValue], segments["forecast:macro"])[-1] = deepcopy(current)
    elif target == "view_original":
        views = cast(dict[str, JsonValue], checkpoint["forecast_views"])
        cast(dict[str, JsonValue], views["macro"])["adjustment_reason"] = "forged business"
        aggregate = cast(dict[str, JsonValue], checkpoint["forecast"])
        cast(dict[str, JsonValue], cast(list[JsonValue], aggregate["views"])[0])[
            "adjustment_reason"
        ] = "forged business"
    elif target == "aggregate":
        cast(dict[str, JsonValue], checkpoint["forecast"])["disagreement"] = 0.99
    else:
        checkpoint["forecast_views"] = {}


@pytest.mark.parametrize(
    "target",
    [
        "round_owner",
        "round_input",
        "round_upstream",
        "turn_owner",
        "turn_prompt",
        "turn_input",
        "view_original",
        "aggregate",
        "view_index",
    ],
)
async def test_corrupt_forecast_proof_is_rejected_before_missing_costs_can_mask_it(
    forecast_environment: ForecastEnvironment, tmp_path: Path, target: str
) -> None:
    env = forecast_environment
    harness = make_harness(env, tmp_path)
    run = await harness.runner.run_until("r1", ResearchStage.FORECAST)
    checkpoint = deepcopy(run.checkpoint)
    corrupt(checkpoint, target)
    changed = env.runs.save_checkpoint("r1", checkpoint, run.version)
    with pytest.raises(CoreError) as caught:
        await load_plan_inputs(
            changed,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
            session_logs=env.logs,
        )
    assert caught.value.code is not ErrorCode.FEATURE_NOT_FOUND
    current = env.runs.get_run("r1")
    assert current is not None and current.version == changed.version
    assert current.checkpoint == checkpoint
    assert len(harness.backend.prompts) == 3


async def test_whole_old_forecast_checkpoint_cannot_roll_back_latest_completed_round(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
) -> None:
    env = forecast_environment
    harness = make_harness(env, tmp_path)
    old = await harness.runner.run_until("r1", ResearchStage.FORECAST)
    await complete_then_new_evidence(harness)
    latest = await harness.runner.run_until("r1", ResearchStage.FORECAST)
    rollback = env.runs.save_checkpoint("r1", deepcopy(old.checkpoint), latest.version)
    with pytest.raises(CoreError) as caught:
        await load_plan_inputs(
            rollback,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
            session_logs=env.logs,
        )
    assert caught.value.code is not ErrorCode.FEATURE_NOT_FOUND
    assert len(harness.backend.prompts) == 6


@pytest.mark.parametrize("stage", [ResearchStage.FORECAST, ResearchStage.REVIEW])
async def test_loader_does_not_authorize_other_actual_stages(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
    stage: ResearchStage,
) -> None:
    env = forecast_environment
    harness = make_harness(env, tmp_path)
    run: ResearchRun = env.run
    if stage is ResearchStage.REVIEW:
        run = await harness.runner.run_until("r1", ResearchStage.FORECAST)
        run = env.runs.transition("r1", stage, run.checkpoint, run.version)
    with pytest.raises(CoreError) as caught:
        await load_plan_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
            session_logs=env.logs,
        )
    assert caught.value.code is ErrorCode.STAGE_TRANSITION_INVALID
