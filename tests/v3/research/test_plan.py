"""PLAN 失败保留真实预测，旧方案归档后崩溃不能重新成为当前成功。"""

from datetime import datetime
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.plan_inputs import VerifiedPlanInputs
from packages.core_v3.research import stage_plan as plan_module
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.stage_plan import PlanStage
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from ..forecast.test_inputs import ForecastEnvironment
from ..forecast.test_plan_inputs_support import plan_harness as plan_harness
from .test_forecast_support import ForecastHarness, make_harness
from .test_forecast_support import forecast_environment as forecast_environment
from .test_model_turn_support import SimulatedCrash


def plan_runner(env: ForecastEnvironment, workspace: Path) -> ResearchRunner:
    stage = PlanStage(
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=workspace,
        session_logs=env.logs,
    )
    return ResearchRunner(env.runs, {ResearchStage.PLAN: stage})


async def test_missing_costs_fail_plan_and_preserve_the_real_forecast(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
) -> None:
    env = forecast_environment
    harness = make_harness(env, tmp_path)
    run = await harness.runner.run_until("r1", ResearchStage.FORECAST)
    with pytest.raises(CoreError) as caught:
        await plan_runner(env, tmp_path).run_until("r1", ResearchStage.PLAN)
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND
    failed = env.runs.get_run("r1")
    assert failed is not None and failed.stage is ResearchStage.FAILED
    assert "plan" not in failed.checkpoint and "plan_history" not in failed.checkpoint
    assert failed.checkpoint["forecast"] == run.checkpoint["forecast"]
    assert len(harness.backend.prompts) == 3


async def test_crash_after_archive_preserves_history_once_and_cannot_reuse_old_plan(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = forecast_environment
    harness = make_harness(env, tmp_path)
    run = await harness.runner.run_until("r1", ResearchStage.FORECAST)
    old: dict[str, JsonValue] = {"old": "real previous business result placeholder"}
    env.runs.save_checkpoint("r1", {**run.checkpoint, "plan": old}, run.version)
    original_loader = plan_module.load_plan_inputs

    async def crash(*args: object, **kwargs: object) -> VerifiedPlanInputs:
        raise SimulatedCrash

    monkeypatch.setattr(plan_module, "load_plan_inputs", crash)
    with pytest.raises(SimulatedCrash):
        await plan_runner(env, tmp_path).run_until("r1", ResearchStage.PLAN)
    interrupted = env.runs.get_run("r1")
    assert interrupted is not None and interrupted.stage is ResearchStage.PLAN
    assert "plan" not in interrupted.checkpoint
    assert interrupted.checkpoint["plan_history"] == [{"sha256": digest(old), "plan": old}]
    monkeypatch.setattr(plan_module, "load_plan_inputs", original_loader)
    with pytest.raises(CoreError) as caught:
        await plan_runner(env, tmp_path).run_until("r1", ResearchStage.PLAN)
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND
    resumed = env.runs.get_run("r1")
    assert resumed is not None and "plan" not in resumed.checkpoint
    assert resumed.checkpoint["plan_history"] == interrupted.checkpoint["plan_history"]


async def test_verified_plan_enters_review_without_any_extra_model_call(
    plan_harness: ForecastHarness,
    tmp_path: Path,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await value.runner.run_until("r1", ResearchStage.FORECAST)
    calls = list(value.backend.calls)
    completed = await plan_runner(env, tmp_path).run_until("r1", ResearchStage.PLAN)
    assert completed.stage is ResearchStage.REVIEW and value.backend.calls == calls
    plan = completed.checkpoint["plan"]
    assert isinstance(plan, dict)
    assert isinstance(plan["as_of"], str)
    assert plan["run_id"] == "r1" and datetime.fromisoformat(plan["as_of"]) == run.as_of
    assert completed.checkpoint["forecast"] == run.checkpoint["forecast"]
    assert "plan_history" not in completed.checkpoint and "report_id" not in completed.checkpoint


async def test_archive_deduplicates_same_content_after_ambiguous_restart(
    plan_harness: ForecastHarness,
    tmp_path: Path,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await value.runner.run_until("r1", ResearchStage.FORECAST)
    old: dict[str, JsonValue] = {"previous": "same content already archived"}
    history: list[JsonValue] = [{"sha256": digest(old), "plan": old}]
    run = env.runs.save_checkpoint(
        "r1",
        {**run.checkpoint, "plan": old, "plan_history": history},
        run.version,
    )
    env.executions.begin(run)
    completed = await plan_runner(env, tmp_path).run_until("r1", ResearchStage.PLAN)
    assert completed.stage is ResearchStage.REVIEW
    assert completed.checkpoint["plan_history"] == history and completed.checkpoint["plan"] != old
