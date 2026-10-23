"""每次审核重验原件，通过才发布，退回时停在证据阶段。"""

from pathlib import Path
from typing import cast

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.review_inputs import load_review_inputs
from packages.core_v3.research.reviewer import IndependentReviewer
from packages.core_v3.research.runner_types import StageContext, StageResult
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchState


def _invalid(reason: str) -> CoreError:
    return CoreError(
        ErrorCode.STAGE_TRANSITION_INVALID, "独立审核上下文或历史不一致。", reason=reason
    )


def _archive(context: StageContext) -> None:
    run = context.run
    if run.stage is not ResearchStage.REVIEW or run.state is not ResearchState.RUNNING:
        raise _invalid("review_stage_or_state_invalid")
    if context.get_attempt(context.attempt_id).status != "executing":
        raise _invalid("review_attempt_invalid")
    checkpoint = run.checkpoint
    if "review" not in checkpoint:
        return
    history = checkpoint.get("review_history", [])
    if not isinstance(history, list) or any(
        not isinstance(item, dict)
        or set(item) != {"sha256", "review"}
        or item["sha256"] != digest(item["review"])
        for item in history
    ):
        raise _invalid("review_history_invalid")
    previous = checkpoint["review"]
    fingerprint = digest(previous)
    entry: dict[str, JsonValue] = {"sha256": fingerprint, "review": previous}
    archived: list[JsonValue] = (
        history
        if any(isinstance(item, dict) and item["sha256"] == fingerprint for item in history)
        else [*history, cast(JsonValue, entry)]
    )
    context.save_checkpoint(
        {
            **{key: value for key, value in checkpoint.items() if key != "review"},
            "review_history": archived,
        }
    )


class ReviewStage:
    def __init__(
        self,
        features: FeatureStore,
        artifacts: ArtifactStore,
        cassettes: CassetteStore,
        executions: ExecutionStore,
        reviewer: IndependentReviewer,
        *,
        workspace_path: Path,
        preset: str = "decision-hub-v3",
        session_logs: SessionLogStore | None = None,
    ) -> None:
        self.features, self.artifacts, self.cassettes = features, artifacts, cassettes
        self.executions, self.reviewer = executions, reviewer
        self.workspace, self.preset, self.logs = workspace_path, preset, session_logs

    async def execute(self, context: StageContext) -> StageResult:
        return await self._review(context)

    async def resume(self, context: StageContext) -> StageResult:
        return await self._review(context)

    async def _review(self, context: StageContext) -> StageResult:
        _archive(context)
        inputs = await load_review_inputs(
            context.run,
            self.features,
            self.artifacts,
            self.cassettes,
            self.executions,
            workspace_path=self.workspace,
            preset=self.preset,
            session_logs=self.logs,
        )
        decision = await self.reviewer.review(context, inputs)
        context.save_checkpoint(
            {
                **context.run.checkpoint,
                "review": cast(dict[str, JsonValue], decision.model_dump(mode="json")),
            }
        )
        next_stage = (
            ResearchStage.PUBLISH if decision.verdict == "approve" else ResearchStage.EVIDENCE
        )
        return StageResult(context.run.checkpoint, next_stage)
