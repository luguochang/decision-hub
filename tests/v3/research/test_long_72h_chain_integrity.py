"""72h不能以旧版本或缺失审核来源进入独立模型执行。"""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.research.review_inputs import load_review_inputs
from packages.core_v3.research.reviewer import IndependentReviewer
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from .test_forecast_support import ForecastHarness
from .test_long_72h_chain import chain_72h as chain_72h
from .test_plan import plan_runner
from .test_reviewer_support import ReviewProofExecutor


@pytest.mark.parametrize("damage", ["legacy_plan", "missing_audit", "wrong_window"])
async def test_72h_misbound_review_fails_before_executor(
    chain_72h: ForecastHarness, tmp_path: Path, damage: str
) -> None:
    env = chain_72h.env
    await chain_72h.runner.run_until("r1", ResearchStage.FORECAST)
    run = await plan_runner(env, tmp_path).run_until("r1", ResearchStage.PLAN)
    inputs = await load_review_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=tmp_path,
        session_logs=env.logs,
    )
    if damage == "legacy_plan":
        inputs = replace(inputs, plan=inputs.plan.model_copy(update={"schema_version": 2}))
    elif damage == "missing_audit":
        inputs = replace(inputs, audit_provenance=None)
    else:
        manifest = deepcopy(inputs.parents.inputs.input_manifest)
        window = cast(dict[str, JsonValue], manifest["long_window"])
        window["horizon"] = "24h"
        manifest["long_window_sha256"] = digest(window)
        parents = replace(
            inputs.parents,
            inputs=inputs.parents.inputs.model_copy(update={"input_manifest": manifest}),
        )
        inputs = replace(inputs, parents=parents)
    attempt = env.executions.begin(run)
    context = StageContext(env.executions, run, attempt.attempt_id)
    executor = ReviewProofExecutor()
    with pytest.raises(CoreError):
        await IndependentReviewer(executor).review(context, inputs)
    assert executor.calls == [] and "review" not in context.run.checkpoint
