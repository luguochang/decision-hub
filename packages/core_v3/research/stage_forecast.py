"""同一冻结输入串行三个独立观点，全部原件核验后进入方案阶段。"""

from typing import cast

from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.aggregator import aggregate_views
from packages.core_v3.forecast.bindings import FORECAST_ROLES
from packages.core_v3.forecast.inputs import load_forecast_inputs
from packages.core_v3.forecast.llm_adjuster import LlmAdjuster
from packages.core_v3.forecast.llm_models import ForecastView
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.forecast_rounds import bind_inputs, enter_round
from packages.core_v3.research.runner_types import StageContext, StageResult
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import JsonValue, ResearchStage


class ForecastStage:
    def __init__(
        self,
        features: FeatureStore,
        artifacts: ArtifactStore,
        cassettes: CassetteStore,
        executions: ExecutionStore,
        adjuster: LlmAdjuster,
        *,
        session_logs: SessionLogStore | None = None,
    ) -> None:
        self.features, self.artifacts, self.cassettes = features, artifacts, cassettes
        self.executions, self.adjuster, self.logs = executions, adjuster, session_logs

    async def execute(self, context: StageContext) -> StageResult:
        return await self._forecast(context)

    async def resume(self, context: StageContext) -> StageResult:
        return await self._forecast(context)

    async def _forecast(self, context: StageContext) -> StageResult:
        current = enter_round(context)
        inputs = await load_forecast_inputs(
            context.run,
            self.features,
            self.artifacts,
            self.cassettes,
            self.executions,
            session_logs=self.logs,
        )
        bind_inputs(context, current, inputs)
        views: list[ForecastView] = []
        for key, role in FORECAST_ROLES:
            views.append(await self.adjuster.estimate(context, inputs, view_key=key, role=role))
        aggregate = aggregate_views(inputs, views)
        context.save_checkpoint(
            {
                **context.run.checkpoint,
                "forecast": cast(dict[str, JsonValue], aggregate.model_dump(mode="json")),
            }
        )
        return StageResult(context.run.checkpoint, ResearchStage.PLAN)
