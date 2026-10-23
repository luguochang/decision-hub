"""已核原件先持久化为不可变候选，研究终态提交后才对外公开。"""

from pathlib import Path

from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.base_rate_inputs import BaseRateReference
from packages.core_v3.forecast.base_rate_models import canonical_bytes
from packages.core_v3.forecast.plan_cost_inputs import PlanCostReference
from packages.core_v3.reporting.snapshot import build_snapshot
from packages.core_v3.reporting.snapshot_models import ResearchSnapshot
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.publish_inputs import VerifiedPublication, load_publish_inputs
from packages.core_v3.research.runner_types import StageContext, StageResult
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import ResearchStage, ResearchState

_STABLE_KEYS = (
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


def _invalid(reason: str) -> CoreError:
    return CoreError(ErrorCode.STAGE_TRANSITION_INVALID, "发布上下文或候选不一致。", reason=reason)


def _observations(context: StageContext, publication: VerifiedPublication) -> list[str]:
    manifest = publication.inputs.parents.inputs.input_manifest
    selected = manifest.get("source_observation_ids")
    if (
        not isinstance(selected, list)
        or not selected
        or any(not isinstance(item, str) or not item.strip() for item in selected)
    ):
        raise _invalid("publish_source_observations_missing")
    result = [item for item in selected if isinstance(item, str)]
    base = BaseRateReference.model_validate_json(
        canonical_bytes(context.run.checkpoint.get("base_rate_inputs"))
    )
    costs = PlanCostReference.model_validate_json(
        canonical_bytes(context.run.checkpoint.get("plan_cost_inputs"))
    )
    return sorted(
        {
            *result,
            base.artifact_observation_id,
            costs.artifact_observation_id,
            costs.policy_observation_id,
            costs.quote_observation_id,
        }
    )


def _session_ends(publication: VerifiedPublication) -> dict[str, int]:
    parents = publication.inputs.parents
    result = {
        parents.inputs.evidence.session_id: parents.inputs.evidence.end_seq,
        **{view.session_id: view.end_seq for view in parents.forecast.views},
        publication.review.session_id: publication.review.end_seq,
    }
    if len(result) != 5:
        raise _invalid("publish_sessions_not_independent")
    return result


def _snapshot(
    context: StageContext,
    publication: VerifiedPublication,
    artifacts: ArtifactStore,
    logs: SessionLogStore | None,
) -> ResearchSnapshot:
    snapshot = build_snapshot(
        context.run,
        artifacts,
        _observations(context, publication),
        session_logs=logs,
        session_ids=sorted(_session_ends(publication)),
    )
    if any(log.availability != "available" for log in snapshot.body.session_logs):
        raise CoreError(
            ErrorCode.FEATURE_NOT_FOUND,
            "发布所需会话日志缺失。",
            reason="publish_session_logs_missing",
        )
    return snapshot


def _complete_snapshot(
    context: StageContext,
    publication: VerifiedPublication,
    snapshot: ResearchSnapshot,
    logs: SessionLogStore | None,
) -> None:
    if any(
        canonical_bytes(snapshot.body.run.checkpoint.get(key))
        != canonical_bytes(context.run.checkpoint.get(key))
        for key in _STABLE_KEYS
    ):
        raise CoreError(
            ErrorCode.REPLAY_MISMATCH,
            "候选快照与已核研究输入不一致。",
            reason="publish_candidate_checkpoint_mismatch",
        )
    observed = sorted(item.observation_id for item in snapshot.body.artifacts)
    endings = _session_ends(publication)
    captured = {item.session_id: item for item in snapshot.body.session_logs}
    if observed != _observations(context, publication) or set(captured) != set(endings):
        raise CoreError(
            ErrorCode.REPLAY_MISMATCH,
            "候选快照缺少本轮原件。",
            reason="publish_candidate_incomplete",
        )
    if logs is None:
        raise CoreError(
            ErrorCode.FEATURE_NOT_FOUND,
            "发布所需会话日志缺失。",
            reason="publish_session_logs_missing",
        )
    for session_id, end in endings.items():
        saved = captured[session_id]
        actual = logs.read(session_id)
        if (
            saved.availability != "available"
            or not saved.entries
            or saved.entries[-1].event_seq < end
            or len(actual) < len(saved.entries)
            or any(
                (entry.entry_hash, entry.prefix_hash) != (original.entry_hash, original.prefix_hash)
                for entry, original in zip(saved.entries, actual, strict=False)
            )
        ):
            raise CoreError(
                ErrorCode.REPLAY_MISMATCH,
                "候选快照会话前缀不完整。",
                reason="publish_candidate_log_mismatch",
            )


class PublishStage:
    def __init__(
        self,
        features: FeatureStore,
        artifacts: ArtifactStore,
        cassettes: CassetteStore,
        executions: ExecutionStore,
        reports: ReportStore,
        *,
        workspace_path: Path,
        preset: str = "decision-hub-v3",
        session_logs: SessionLogStore | None = None,
    ) -> None:
        self.features, self.artifacts, self.cassettes = features, artifacts, cassettes
        self.executions, self.reports = executions, reports
        self.workspace, self.preset, self.logs = workspace_path, preset, session_logs

    async def execute(self, context: StageContext) -> StageResult:
        return await self._publish(context)

    async def resume(self, context: StageContext) -> StageResult:
        return await self._publish(context)

    async def _publish(self, context: StageContext) -> StageResult:
        if (
            context.run.stage is not ResearchStage.PUBLISH
            or context.run.state is not ResearchState.RUNNING
        ):
            raise _invalid("publish_stage_or_state_invalid")
        if context.get_attempt(context.attempt_id).status != "executing":
            raise _invalid("publish_attempt_invalid")
        if self.reports.db_path != self.executions.db_path:
            raise _invalid("publish_store_mismatch")
        publication = await load_publish_inputs(
            context.run,
            self.features,
            self.artifacts,
            self.cassettes,
            self.executions,
            workspace_path=self.workspace,
            preset=self.preset,
            session_logs=self.logs,
        )
        stored = self.reports.candidate_for_run(context.run.run_id)
        if stored is None:
            try:
                snapshot = _snapshot(context, publication, self.artifacts, self.logs)
            except (ValidationError, ValueError, TypeError) as error:
                raise _invalid("publish_snapshot_inputs_invalid") from error
        elif stored.record.identity != publication.identity:
            raise CoreError(
                ErrorCode.REPLAY_MISMATCH,
                "已保存报告属于另一组发布输入。",
                reason="publish_candidate_business_mismatch",
            )
        else:
            snapshot = stored.snapshot
        _complete_snapshot(context, publication, snapshot, self.logs)
        if stored is None:
            stored = self.reports.put(publication.identity, snapshot)
        context.save_checkpoint({**context.run.checkpoint, "report_id": stored.record.report_id})
        return StageResult(context.run.checkpoint, ResearchStage.DONE)
