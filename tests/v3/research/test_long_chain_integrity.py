"""独立审查：长周期错版本、错窗口或改写来源均在执行器前拒绝。"""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.base_rate_models import base_rate_config
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.research.review_inputs import load_review_inputs
from packages.core_v3.research.reviewer import IndependentReviewer
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from .test_forecast_support import ForecastHarness
from .test_long_chain_support import long_chain as long_chain
from .test_plan import plan_runner
from .test_reviewer_support import ReviewProofExecutor


@pytest.mark.parametrize(
    "damage", ["legacy_plan", "missing_audit", "legacy_config", "window", "nan"]
)
async def test_long_misbound_audit_or_window_never_reaches_model(
    long_chain: ForecastHarness, tmp_path: Path, damage: str
) -> None:
    env = long_chain.env
    await long_chain.runner.run_until("r1", ResearchStage.FORECAST)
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
    assert inputs.audit_provenance is not None
    if damage == "legacy_plan":
        inputs = replace(inputs, plan=inputs.plan.model_copy(update={"schema_version": 2}))
    elif damage == "missing_audit":
        inputs = replace(inputs, audit_provenance=None)
    elif damage == "window":
        manifest = deepcopy(inputs.parents.inputs.input_manifest)
        window = cast(dict[str, JsonValue], manifest["long_window"])
        window["minute_window_start"] = (run.as_of - timedelta(hours=24)).isoformat()
        manifest["long_window_sha256"] = digest(window)
        parents = replace(
            inputs.parents,
            inputs=inputs.parents.inputs.model_copy(update={"input_manifest": manifest}),
        )
        inputs = replace(inputs, parents=parents)
    else:
        audit = deepcopy(inputs.audit_provenance)
        base = cast(dict[str, JsonValue], audit["base_rate"])
        if damage == "legacy_config":
            config = base_rate_config("4h")
            base["config"] = cast(dict[str, JsonValue], config.model_dump(mode="json"))
            base["config_sha256"] = config.sha256
        else:
            base["sample_examples"] = [float("nan")]
        inputs = replace(inputs, audit_provenance=audit)
    attempt = env.executions.begin(run)
    context = StageContext(env.executions, run, attempt.attempt_id)
    executor = ReviewProofExecutor()
    with pytest.raises(CoreError):
        await IndependentReviewer(executor).review(context, inputs)
    assert executor.calls == [] and "review" not in context.run.checkpoint
