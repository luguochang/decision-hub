"""审核输入只读证明当前方案；上游原件核验不能由业务缓存替代。"""

from dataclasses import dataclass
from decimal import DecimalException
from pathlib import Path

from pydantic import ConfigDict, TypeAdapter, ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.base_rate_models import canonical_bytes
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.plan_inputs import VerifiedPlanInputs, load_plan_inputs
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.forecast.plan_policy import plan_requires_audit
from packages.core_v3.forecast.planner import build_plan
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.review_provenance import build_review_provenance
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import (
    JsonValue,
    ResearchRun,
    ResearchStage,
    ResearchState,
)

_CHECKPOINT = TypeAdapter(dict[str, JsonValue], config=ConfigDict(strict=True, allow_inf_nan=False))
_KEYS = (
    "prepared",
    "evidence",
    "evidence_execution",
    "evidence_turn",
    "evidence_session",
    "base_rate_inputs",
    "forecast",
    "forecast_views",
    "forecast_round",
    "model_turns",
    "model_turn_segments",
    "plan_cost_inputs",
    "plan",
)


@dataclass(frozen=True)
class VerifiedReviewInputs:
    parents: VerifiedPlanInputs
    plan: PlanBundle
    input_manifest: dict[str, JsonValue]
    audit_provenance: dict[str, JsonValue] | None = None


def _invalid(reason: str) -> CoreError:
    return CoreError(
        ErrorCode.STAGE_TRANSITION_INVALID, "审核输入未通过当前方案与原件核验。", reason=reason
    )


def _authority(run: ResearchRun, executions: ExecutionStore, stage: ResearchStage) -> None:
    if stage not in (ResearchStage.REVIEW, ResearchStage.PUBLISH):
        raise _invalid("review_expected_stage_invalid")
    _CHECKPOINT.validate_python(run.checkpoint, strict=True)
    actual = executions.store.get_run(run.run_id)
    if (
        actual is None
        or (actual.run_id, actual.symbol, actual.horizon, actual.as_of)
        != (run.run_id, run.symbol, run.horizon, run.as_of)
        or actual.state is not ResearchState.RUNNING
        or run.state is not ResearchState.RUNNING
        or actual.stage is not stage
        or run.stage is not stage
    ):
        raise _invalid("review_run_identity_or_stage_mismatch")
    if any(
        canonical_bytes(actual.checkpoint.get(key)) != canonical_bytes(run.checkpoint.get(key))
        for key in _KEYS
    ):
        raise _invalid("review_upstream_checkpoint_changed")


def _owner(run: ResearchRun, executions: ExecutionStore) -> str:
    owner = executions.latest_attempt(run.run_id, ResearchStage.PLAN)
    if owner is None or (
        owner.run_id != run.run_id
        or owner.stage is not ResearchStage.PLAN
        or owner.status != "completed"
        or owner.finished_at is None
    ):
        raise _invalid("review_plan_not_completed")
    return owner.attempt_id


def _plan(run: ResearchRun, parents: VerifiedPlanInputs) -> PlanBundle:
    value = run.checkpoint.get("plan")
    original = _CHECKPOINT.validate_python(value, strict=True)
    parsed = PlanBundle.model_validate_json(canonical_bytes(original))
    parsed = PlanBundle.model_validate(parsed.model_dump(mode="python", warnings="error"))
    expected = build_plan(
        parents.inputs, parents.forecast, parents.costs, schema_version=parsed.schema_version
    )
    if parsed != expected or canonical_bytes(original) != canonical_bytes(
        expected.model_dump(mode="json")
    ):
        raise _invalid("review_plan_derivation_mismatch")
    return expected


def _manifest(
    run: ResearchRun, parents: VerifiedPlanInputs, plan: PlanBundle, owner: str
) -> dict[str, JsonValue]:
    return {
        "run_id": run.run_id,
        "symbol": run.symbol,
        "horizon": run.horizon,
        "as_of": run.as_of.isoformat(),
        "target_end": plan.target_end.isoformat(),
        "prepared_sha256": digest(run.checkpoint["prepared"]),
        "evidence_sha256": digest(run.checkpoint["evidence"]),
        "base_rate_reference_sha256": digest(run.checkpoint["base_rate_inputs"]),
        "base_rate_result_sha256": digest(parents.inputs.base_rate.model_dump(mode="json")),
        "forecast_sha256": digest(parents.forecast.model_dump(mode="json")),
        "plan_cost_reference_sha256": digest(run.checkpoint["plan_cost_inputs"]),
        "cost_manifest_sha256": parents.costs.manifest_sha256,
        "plan_sha256": digest(plan.model_dump(mode="json")),
        "forecast_inputs_sha256": digest(parents.inputs.input_manifest),
        "plan_attempt_id": owner,
    }


async def load_review_inputs(
    run: ResearchRun,
    features: FeatureStore,
    artifacts: ArtifactStore,
    cassettes: CassetteStore,
    executions: ExecutionStore,
    *,
    workspace_path: Path,
    preset: str = "decision-hub-v3",
    session_logs: SessionLogStore | None = None,
    expected_stage: ResearchStage = ResearchStage.REVIEW,
) -> VerifiedReviewInputs:
    try:
        _authority(run, executions, expected_stage)
        owner = _owner(run, executions)
        parents = await load_plan_inputs(
            run,
            features,
            artifacts,
            cassettes,
            executions,
            workspace_path=workspace_path,
            preset=preset,
            session_logs=session_logs,
            expected_stage=expected_stage,
        )
        plan = _plan(run, parents)
        _authority(run, executions, expected_stage)
        if _owner(run, executions) != owner:
            raise _invalid("review_plan_owner_changed")
        provenance = (
            build_review_provenance(run, parents)
            if plan_requires_audit(plan.schema_version)
            else None
        )
        return VerifiedReviewInputs(parents, plan, _manifest(run, parents, plan, owner), provenance)
    except (
        ValidationError,
        ValueError,
        TypeError,
        KeyError,
        DecimalException,
        OverflowError,
    ) as error:
        raise _invalid("review_input_original_invalid") from error
