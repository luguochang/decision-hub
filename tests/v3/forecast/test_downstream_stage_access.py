"""审核与发布读取实际所处阶段的父原件，默认PLAN入口仍严格。"""

from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.plan_inputs import load_plan_inputs
from packages.core_v3.research.state_machine import ResearchStage

from ..research.test_forecast_support import ForecastHarness
from .test_plan_inputs_support import plan_harness as plan_harness


@pytest.mark.parametrize("target", [ResearchStage.REVIEW, ResearchStage.PUBLISH])
async def test_explicit_review_or_publish_can_read_same_frozen_plan_parents(
    plan_harness: ForecastHarness, tmp_path: Path, target: ResearchStage
) -> None:
    harness, env = plan_harness, plan_harness.env
    run = await harness.runner.run_until("r1", ResearchStage.FORECAST)
    before = await load_plan_inputs(
        run, env.features, env.artifacts, env.cassettes, env.executions, workspace_path=tmp_path
    )
    for stage in (ResearchStage.REVIEW, ResearchStage.PUBLISH):
        run = env.runs.transition("r1", stage, run.checkpoint, run.version)
        if stage is target:
            break
    after = await load_plan_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=tmp_path,
        expected_stage=target,
    )
    assert before == after
    with pytest.raises(CoreError):
        await load_plan_inputs(
            run, env.features, env.artifacts, env.cassettes, env.executions, workspace_path=tmp_path
        )


@pytest.mark.parametrize("target", [ResearchStage.FORECAST, ResearchStage.EVIDENCE])
async def test_downstream_plan_reader_cannot_use_other_stages(
    plan_harness: ForecastHarness, tmp_path: Path, target: ResearchStage
) -> None:
    env = plan_harness.env
    run = await plan_harness.runner.run_until("r1", ResearchStage.FORECAST)
    with pytest.raises(CoreError):
        await load_plan_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
            expected_stage=target,
        )
