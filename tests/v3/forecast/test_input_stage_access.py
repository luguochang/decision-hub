"""下游只读核验显式指定阶段，不伪造研究阶段或放宽默认入口。"""

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.inputs import load_forecast_inputs
from packages.core_v3.research.state_machine import ResearchStage

from .test_inputs import ForecastEnvironment
from .test_inputs import forecast_environment as forecast_environment


async def test_plan_stage_can_explicitly_recheck_original_forecast_inputs(
    forecast_environment: ForecastEnvironment,
) -> None:
    env = forecast_environment
    before = await load_forecast_inputs(
        env.run, env.features, env.artifacts, env.cassettes, env.executions
    )
    env.run = env.runs.transition("r1", ResearchStage.PLAN, env.run.checkpoint, env.run.version)
    after = await load_forecast_inputs(
        env.run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        expected_stage=ResearchStage.PLAN,
    )
    assert after == before
    with pytest.raises(CoreError):
        await load_forecast_inputs(
            env.run, env.features, env.artifacts, env.cassettes, env.executions
        )


@pytest.mark.parametrize("stage", [ResearchStage.EVIDENCE, ResearchStage.REVIEW])
async def test_explicit_downstream_access_rejects_other_stages(
    forecast_environment: ForecastEnvironment, stage: ResearchStage
) -> None:
    env = forecast_environment
    with pytest.raises(CoreError):
        await load_forecast_inputs(
            env.run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            expected_stage=stage,
        )
