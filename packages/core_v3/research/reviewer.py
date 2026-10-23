"""当前方案上的独立审核；成功原答落盘后才解析，不以缓存默认批准。"""

from copy import deepcopy
from decimal import DecimalException
from typing import Protocol, cast

from pydantic import ConfigDict, TypeAdapter, ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.aggregation_models import ForecastAggregate
from packages.core_v3.forecast.base_rate_models import canonical_bytes
from packages.core_v3.forecast.input_models import ForecastInputs, digest
from packages.core_v3.forecast.plan_cost_models import PlanCostInputs
from packages.core_v3.forecast.plan_inputs import VerifiedPlanInputs
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.forecast.plan_policy import plan_requires_audit
from packages.core_v3.forecast.planner import build_plan
from packages.core_v3.research.model_turn_models import RecordedModelTurn
from packages.core_v3.research.review_bindings import (
    REVIEW_SLOT,
    make_review_binding,
    review_materials,
    review_prompt,
)
from packages.core_v3.research.review_inputs import VerifiedReviewInputs
from packages.core_v3.research.review_models import ReviewDecision, ReviewResponse
from packages.core_v3.research.review_provenance import build_review_provenance
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchState

_JSON = TypeAdapter(dict[str, JsonValue], config=ConfigDict(strict=True, allow_inf_nan=False))


class TurnExecutor(Protocol):
    async def complete(
        self,
        context: StageContext,
        *,
        slot: str,
        input_manifest: dict[str, JsonValue],
        prompt: str,
        session_id: str | None = None,
    ) -> RecordedModelTurn: ...


def invalid(reason: str) -> CoreError:
    return CoreError(
        ErrorCode.STAGE_TRANSITION_INVALID,
        "独立审核的冻结输入不合规。",
        reason=reason,
    )


def rejected(reason: str) -> CoreError:
    return CoreError(ErrorCode.REVIEW_REJECTED, "审核回复未通过业务核验。", reason=reason)


def _expected(context: StageContext, inputs: VerifiedReviewInputs) -> dict[str, JsonValue]:
    run, parents = context.run, inputs.parents
    owner = inputs.input_manifest.get("plan_attempt_id")
    if not isinstance(owner, str) or not owner.strip():
        raise invalid("review_plan_owner_missing")
    return {
        "run_id": run.run_id,
        "symbol": run.symbol,
        "horizon": run.horizon,
        "as_of": run.as_of.isoformat(),
        "target_end": inputs.plan.target_end.isoformat(),
        "prepared_sha256": digest(run.checkpoint.get("prepared")),
        "evidence_sha256": digest(run.checkpoint.get("evidence")),
        "base_rate_reference_sha256": digest(run.checkpoint.get("base_rate_inputs")),
        "base_rate_result_sha256": digest(parents.inputs.base_rate.model_dump(mode="json")),
        "forecast_sha256": digest(run.checkpoint.get("forecast")),
        "plan_cost_reference_sha256": digest(run.checkpoint.get("plan_cost_inputs")),
        "cost_manifest_sha256": parents.costs.manifest_sha256,
        "plan_sha256": digest(run.checkpoint.get("plan")),
        "forecast_inputs_sha256": digest(parents.inputs.input_manifest),
        "plan_attempt_id": owner,
    }


def _parents(context: StageContext, inputs: VerifiedReviewInputs) -> None:
    run, parents, plan = context.run, inputs.parents, inputs.plan
    if (plan.run_id, plan.symbol, plan.horizon, plan.as_of) != (
        run.run_id,
        run.symbol,
        run.horizon,
        run.as_of,
    ):
        raise invalid("review_input_identity_mismatch")
    if plan != build_plan(
        parents.inputs, parents.forecast, parents.costs, schema_version=plan.schema_version
    ):
        raise invalid("review_plan_derivation_mismatch")
    expected = _expected(context, inputs)
    if inputs.input_manifest != expected:
        raise invalid("review_input_manifest_mismatch")
    for key in (
        "prepared_sha256",
        "evidence_sha256",
        "base_rate_reference_sha256",
        "base_rate_result_sha256",
    ):
        if parents.inputs.input_manifest.get(key) != expected[key]:
            raise invalid("review_forecast_inputs_stale")
    if (
        digest(parents.inputs.evidence.model_dump(mode="json")) != expected["evidence_sha256"]
        or digest(plan.model_dump(mode="json")) != expected["plan_sha256"]
        or digest(parents.forecast.model_dump(mode="json")) != expected["forecast_sha256"]
    ):
        raise invalid("review_parent_original_mismatch")


def _validate(context: StageContext, raw: VerifiedReviewInputs) -> VerifiedReviewInputs:
    run = context.run
    if run.state is not ResearchState.RUNNING or run.stage is not ResearchStage.REVIEW:
        raise invalid("review_stage_mismatch")
    if context.get_attempt(context.attempt_id).status != "executing":
        raise invalid("review_attempt_not_executing")
    try:
        parents = VerifiedPlanInputs(
            ForecastInputs.model_validate(
                raw.parents.inputs.model_dump(mode="python", warnings="error")
            ),
            ForecastAggregate.model_validate(
                raw.parents.forecast.model_dump(mode="python", warnings="error")
            ),
            PlanCostInputs.model_validate(
                raw.parents.costs.model_dump(mode="python", warnings="error")
            ),
        )
        plan = PlanBundle.model_validate(raw.plan.model_dump(mode="python", warnings="error"))
        inputs = VerifiedReviewInputs(
            parents,
            plan,
            _JSON.validate_python(raw.input_manifest, strict=True),
            None
            if raw.audit_provenance is None
            else _JSON.validate_python(raw.audit_provenance, strict=True),
        )
        _parents(context, inputs)
        if plan_requires_audit(
            plan.schema_version
        ) and inputs.audit_provenance != build_review_provenance(run, parents):
            raise invalid("review_provenance_mismatch")
        return inputs
    except (
        ValueError,
        TypeError,
        KeyError,
        ValidationError,
        DecimalException,
        OverflowError,
    ) as error:
        raise invalid("review_inputs_invalid") from error


def _decision(
    context: StageContext,
    inputs: VerifiedReviewInputs,
    binding: dict[str, JsonValue],
    turn: RecordedModelTurn,
) -> ReviewDecision:
    if turn.input_sha256 != digest(binding):
        raise CoreError(
            ErrorCode.REPLAY_MISMATCH,
            "审核原件与输入不一致。",
            reason="review_input_proof_mismatch",
        )
    try:
        raw = _JSON.validate_python(turn.result.output, strict=True)
        response = ReviewResponse.model_validate_json(canonical_bytes(raw))
        plan, result = inputs.plan, turn.result
        return ReviewDecision(
            **response.model_dump(),
            run_id=plan.run_id,
            symbol=plan.symbol,
            horizon=plan.horizon,
            as_of=plan.as_of,
            target_end=plan.target_end,
            attempt_id=context.attempt_id,
            plan_sha256=digest(plan.model_dump(mode="json")),
            forecast_sha256=plan.forecast_sha256,
            cost_manifest_sha256=plan.cost_inputs_sha256,
            evidence_sha256=digest(inputs.parents.inputs.evidence.model_dump(mode="json")),
            input_manifest=binding,
            input_sha256=turn.input_sha256,
            session_id=result.session_id,
            request_id=result.request_id,
            cassette_id=turn.cassette_id,
            turn=result.turn,
            end_seq=result.end_seq,
            original_response=deepcopy(raw),
        )
    except (ValueError, TypeError, KeyError, ValidationError) as error:
        raise rejected("review_response_invalid") from error


class IndependentReviewer:
    def __init__(self, executor: TurnExecutor) -> None:
        self.executor = executor

    async def review(self, context: StageContext, inputs: VerifiedReviewInputs) -> ReviewDecision:
        loaded = _validate(context, inputs)
        binding = make_review_binding(loaded)
        if "review" in context.run.checkpoint:
            context.save_checkpoint(
                {key: value for key, value in context.run.checkpoint.items() if key != "review"}
            )
        turn = await self.executor.complete(
            context,
            slot=REVIEW_SLOT,
            input_manifest=binding,
            prompt=review_prompt(review_materials(loaded)),
        )
        decision = _decision(context, loaded, binding, turn)
        context.save_checkpoint(
            {
                **context.run.checkpoint,
                "review": cast(dict[str, JsonValue], decision.model_dump(mode="json")),
            }
        )
        return decision
