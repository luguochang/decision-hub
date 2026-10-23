"""发布身份仅由当前已完成的批准证明与冻结方案派生。"""

from dataclasses import dataclass
from decimal import DecimalException
from pathlib import Path

from pydantic import ConfigDict, TypeAdapter, ValidationError

from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.reporting.report_models import PublicationIdentity
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.model_turn_models import canonical
from packages.core_v3.research.model_turn_store import TurnStore
from packages.core_v3.research.publish_proof import invalid, review_owner, verify_review_proof
from packages.core_v3.research.review_inputs import VerifiedReviewInputs, load_review_inputs
from packages.core_v3.research.review_models import ReviewDecision
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import (
    JsonValue,
    ResearchRun,
    ResearchStage,
    ResearchState,
)

_JSON = TypeAdapter(dict[str, JsonValue], config=ConfigDict(strict=True, allow_inf_nan=False))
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
    "review",
)


@dataclass(frozen=True)
class VerifiedPublication:
    inputs: VerifiedReviewInputs
    review: ReviewDecision
    identity: PublicationIdentity


def _authority(run: ResearchRun, executions: ExecutionStore) -> None:
    _JSON.validate_python(run.checkpoint, strict=True)
    actual = executions.store.get_run(run.run_id)
    if (
        actual is None
        or (actual.run_id, actual.symbol, actual.horizon, actual.as_of)
        != (run.run_id, run.symbol, run.horizon, run.as_of)
        or run.state is not ResearchState.RUNNING
        or actual.state is not ResearchState.RUNNING
        or run.stage is not ResearchStage.PUBLISH
        or actual.stage is not ResearchStage.PUBLISH
    ):
        raise invalid("publish_run_identity_or_stage_mismatch")
    if any(
        canonical(actual.checkpoint.get(key)) != canonical(run.checkpoint.get(key)) for key in _KEYS
    ):
        raise invalid("publish_upstream_checkpoint_changed")


async def load_publish_inputs(
    run: ResearchRun,
    features: FeatureStore,
    artifacts: ArtifactStore,
    cassettes: CassetteStore,
    executions: ExecutionStore,
    *,
    workspace_path: Path,
    preset: str = "decision-hub-v3",
    session_logs: SessionLogStore | None = None,
) -> VerifiedPublication:
    try:
        _authority(run, executions)
        owner = review_owner(run, executions)
        inputs = await load_review_inputs(
            run,
            features,
            artifacts,
            cassettes,
            executions,
            workspace_path=workspace_path,
            preset=preset,
            session_logs=session_logs,
            expected_stage=ResearchStage.PUBLISH,
        )
        review = await verify_review_proof(
            run,
            inputs,
            cassettes,
            executions,
            TurnStore(cassettes, str(workspace_path.resolve()), preset),
            session_logs,
            owner,
        )
        _authority(run, executions)
        if review_owner(run, executions).attempt_id != owner.attempt_id:
            raise invalid("publish_review_owner_changed")
        identity = PublicationIdentity(
            run_id=run.run_id,
            symbol=inputs.plan.symbol,
            horizon=inputs.plan.horizon,
            as_of=run.as_of,
            target_end=inputs.plan.target_end,
            review_attempt_id=owner.attempt_id,
            review_input_sha256=review.input_sha256,
            plan_sha256=review.plan_sha256,
            review_sha256=digest(review.model_dump(mode="json")),
        )
        return VerifiedPublication(inputs, review, identity)
    except (
        ValidationError,
        ValueError,
        TypeError,
        KeyError,
        DecimalException,
        OverflowError,
    ) as error:
        raise invalid("publish_input_original_invalid") from error
