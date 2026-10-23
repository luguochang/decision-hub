"""按本轮期限装配已声明市场窗口，训练与成本在任何付费前冻结核验。"""

from functools import partial

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.base_rate import calculate_base_rate
from packages.core_v3.forecast.base_rate_inputs import BaseRateFreezer, load_base_rate_inputs
from packages.core_v3.forecast.base_rate_models import base_rate_config, canonical_bytes
from packages.core_v3.forecast.input_models import minute_reference
from packages.core_v3.forecast.plan_cost_inputs import PlanCostFreezer, load_plan_cost_inputs
from packages.core_v3.forecast.plan_cost_models import PaperCostPolicy
from packages.core_v3.horizons import parse_horizon
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.market_selection import (
    current_market_selection,
    market_feature_types,
)
from packages.core_v3.research.prepared import PreparedInformationSet
from packages.core_v3.research.runner_types import StageContext, StageResult
from packages.core_v3.research.stage_prepare import PrepareStage


class PreparationChecks:
    def __init__(
        self, features: FeatureStore, artifacts: ArtifactStore, policy: PaperCostPolicy
    ) -> None:
        self.features, self.artifacts = features, artifacts
        self.cost = PlanCostFreezer(features, artifacts, policy)

    def __call__(self, context: StageContext) -> None:
        if "base_rate_inputs" not in context.run.checkpoint:
            config = base_rate_config(parse_horizon(context.run.horizon))
            BaseRateFreezer(self.features, self.artifacts, config)(context)
        calculate_base_rate(load_base_rate_inputs(context.run, self.artifacts))
        if "plan_cost_inputs" not in context.run.checkpoint:
            self.cost(context)
        load_plan_cost_inputs(context.run, self.artifacts)
        prepared = PreparedInformationSet.model_validate_json(
            canonical_bytes(context.run.checkpoint.get("prepared"))
        )
        expected = context.run.as_of.replace(second=0, microsecond=0)
        references = [
            minute_reference(item, "")
            for item in prepared.features
            if item.feature_type == "kline_1m"
        ]
        if not references or max(item.at for item in references) != expected:
            raise CoreError(
                ErrorCode.FEATURE_NOT_FOUND,
                "冻结信息集缺少最新完整分钟参考行情。",
                reason="latest_complete_minute_missing",
            )


class MarketPrepareStage:
    def __init__(
        self, features: FeatureStore, artifacts: ArtifactStore, policy: PaperCostPolicy
    ) -> None:
        self.features = features
        self.checks = PreparationChecks(features, artifacts, policy)

    def _stage(self, context: StageContext) -> PrepareStage:
        horizon = context.run.horizon
        if horizon not in ("4h", "24h", "72h"):
            raise CoreError(
                ErrorCode.FEATURE_NOT_FOUND,
                "运行入口尚未开放此研究期限。",
                reason="unsupported_runtime_horizon",
            )
        return PrepareStage(
            self.features,
            feature_types=market_feature_types(horizon),
            extra_freezer=self.checks,
            feature_selector=partial(current_market_selection, horizon=horizon),
        )

    async def execute(self, context: StageContext) -> StageResult:
        return await self._stage(context).execute(context)

    async def resume(self, context: StageContext) -> StageResult:
        return await self._stage(context).resume(context)
