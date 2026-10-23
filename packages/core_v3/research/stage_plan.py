"""核验已完成预测和事前成本后生成纯计算方案，保留被替代方案轨迹。"""

from pathlib import Path
from typing import cast

from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.plan_inputs import invalid, load_plan_inputs
from packages.core_v3.forecast.planner import build_plan
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.runner_types import StageContext, StageResult
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchState


def _archive(context: StageContext) -> None:
    run = context.run
    if run.stage is not ResearchStage.PLAN or run.state is not ResearchState.RUNNING:
        raise invalid("plan_stage_or_state_invalid")
    if context.get_attempt(context.attempt_id).status != "executing":
        raise invalid("plan_attempt_invalid")
    checkpoint = run.checkpoint
    if "plan" not in checkpoint:
        return
    history = checkpoint.get("plan_history", [])
    if not isinstance(history, list) or any(
        not isinstance(item, dict)
        or set(item) != {"sha256", "plan"}
        or item["sha256"] != digest(item["plan"])
        for item in history
    ):
        raise invalid("plan_history_invalid")
    old = checkpoint["plan"]
    fingerprint = digest(old)
    entry: dict[str, JsonValue] = {"sha256": fingerprint, "plan": old}
    archived: list[JsonValue] = (
        history
        if any(isinstance(item, dict) and item["sha256"] == fingerprint for item in history)
        else [*history, cast(JsonValue, entry)]
    )
    context.save_checkpoint(
        {
            **{key: value for key, value in checkpoint.items() if key != "plan"},
            "plan_history": archived,
        }
    )


class PlanStage:
    def __init__(
        self,
        features: FeatureStore,
        artifacts: ArtifactStore,
        cassettes: CassetteStore,
        executions: ExecutionStore,
        *,
        workspace_path: Path,
        preset: str = "decision-hub-v3",
        session_logs: SessionLogStore | None = None,
    ) -> None:
        self.features, self.artifacts, self.cassettes = features, artifacts, cassettes
        self.executions, self.workspace, self.preset = executions, workspace_path, preset
        self.logs = session_logs

    async def execute(self, context: StageContext) -> StageResult:
        return await self._plan(context)

    async def resume(self, context: StageContext) -> StageResult:
        return await self._plan(context)

    async def _plan(self, context: StageContext) -> StageResult:
        _archive(context)
        verified = await load_plan_inputs(
            context.run,
            self.features,
            self.artifacts,
            self.cassettes,
            self.executions,
            workspace_path=self.workspace,
            preset=self.preset,
            session_logs=self.logs,
        )
        plan = build_plan(
            verified.inputs,
            verified.forecast,
            verified.costs,
            schema_version=2 if context.run.horizon == "4h" else 3,
        )
        context.save_checkpoint(
            {
                **context.run.checkpoint,
                "plan": cast(dict[str, JsonValue], plan.model_dump(mode="json")),
            }
        )
        return StageResult(context.run.checkpoint, ResearchStage.REVIEW)
