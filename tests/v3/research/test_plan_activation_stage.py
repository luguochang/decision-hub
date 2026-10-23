"""运行方案阶段输出v4事实，原审核标准与独立会话要求不变。"""

from pathlib import Path

from packages.core_v3.forecast.base_rate_models import canonical_bytes
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.research.review_bindings import review_prompt
from packages.core_v3.research.review_inputs import load_review_inputs
from packages.core_v3.research.state_machine import ResearchStage

from ..forecast.test_plan_inputs_support import plan_harness as plan_harness
from .test_forecast_support import ForecastHarness
from .test_plan import plan_runner


async def test_stage_v4_facts_reach_review_without_another_paid_call(
    plan_harness: ForecastHarness,
    tmp_path: Path,
) -> None:
    harness, env = plan_harness, plan_harness.env
    await harness.runner.run_until("r1", ResearchStage.FORECAST)
    calls = list(harness.backend.calls)
    run = await plan_runner(env, tmp_path).run_until("r1", ResearchStage.PLAN)
    plan = PlanBundle.model_validate_json(canonical_bytes(run.checkpoint["plan"]))
    assert plan.schema_version == 4 and plan.activation is not None
    assert not plan.activation.execution_authorized and harness.backend.calls == calls
    inputs = await load_review_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=tmp_path,
        session_logs=env.logs,
    )
    assert inputs.plan == plan and inputs.audit_provenance is not None
    prompt = review_prompt({"plan": plan.model_dump(mode="json")})
    assert '"activation"' in prompt and "核对来源、逻辑、反证、风险与观望条件" in prompt
