"""领域边界合成样本使用真实临时研究/attempt，原生恢复另有集成测试。"""

from pathlib import Path
from typing import cast

from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.plan_inputs import VerifiedPlanInputs
from packages.core_v3.forecast.planner import build_plan
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.model_turn_models import RecordedModelTurn
from packages.core_v3.research.review_inputs import VerifiedReviewInputs
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchStore

from ..forecast.test_llm_adjuster import ProofExecutor
from ..forecast.test_plan_support import plan_case
from .test_review_models import response


async def review_case(db_path: Path) -> tuple[StageContext, VerifiedReviewInputs]:
    inputs, forecast, costs = await plan_case(db_path)
    plan = build_plan(inputs, forecast, costs)
    runs = ResearchStore(db_path)
    executions = ExecutionStore(runs)
    run = runs.get_run(inputs.run_id)
    assert run is not None
    checkpoint: dict[str, JsonValue] = {
        **run.checkpoint,
        "forecast": cast(dict[str, JsonValue], forecast.model_dump(mode="json")),
        "plan": cast(dict[str, JsonValue], plan.model_dump(mode="json")),
        "plan_cost_inputs": {"synthetic": True, "manifest_sha256": costs.manifest_sha256},
    }
    owner = executions.latest_attempt(run.run_id, ResearchStage.FORECAST)
    assert owner is not None
    run = executions.complete(owner.attempt_id, ResearchStage.PLAN, checkpoint, run.version)
    plan_owner = executions.begin(run)
    run = executions.complete(
        plan_owner.attempt_id, ResearchStage.REVIEW, run.checkpoint, run.version
    )
    attempt = executions.begin(run)
    manifest: dict[str, JsonValue] = {
        "run_id": run.run_id,
        "symbol": run.symbol,
        "horizon": run.horizon,
        "as_of": run.as_of.isoformat(),
        "target_end": inputs.target_end.isoformat(),
        "prepared_sha256": digest(run.checkpoint["prepared"]),
        "evidence_sha256": digest(run.checkpoint["evidence"]),
        "base_rate_reference_sha256": digest(run.checkpoint["base_rate_inputs"]),
        "base_rate_result_sha256": digest(inputs.base_rate.model_dump(mode="json")),
        "forecast_sha256": plan.forecast_sha256,
        "plan_cost_reference_sha256": digest(run.checkpoint["plan_cost_inputs"]),
        "cost_manifest_sha256": costs.manifest_sha256,
        "plan_sha256": digest(plan.model_dump(mode="json")),
        "forecast_inputs_sha256": forecast.inputs_sha256,
        "plan_attempt_id": plan_owner.attempt_id,
    }
    return StageContext(executions, run, attempt.attempt_id), VerifiedReviewInputs(
        VerifiedPlanInputs(inputs, forecast, costs),
        plan,
        manifest,
    )


class ReviewProofExecutor(ProofExecutor):
    def __init__(self, raw: dict[str, JsonValue] | None = None) -> None:
        super().__init__(response() if raw is None else raw)

    async def complete(
        self,
        context: StageContext,
        *,
        slot: str,
        input_manifest: dict[str, JsonValue],
        prompt: str,
        session_id: str | None = None,
    ) -> RecordedModelTurn:
        result = await super().complete(
            context, slot=slot, input_manifest=input_manifest, prompt=prompt, session_id=session_id
        )
        context.save_checkpoint({**context.run.checkpoint, "review_raw_saved": True})
        return result
