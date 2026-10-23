"""使用已冻结的 run.as_of 准备信息集，不在研究阶段补采市场数据。"""

import json
from collections.abc import Callable
from datetime import datetime
from typing import cast

from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.prepared import PreparedFeature, PreparedInformationSet
from packages.core_v3.research.runner_types import StageContext, StageResult
from packages.core_v3.research.state_machine import JsonValue, ResearchRun, ResearchStage

type FeatureSelector = Callable[
    [tuple[PreparedFeature, ...], datetime], tuple[PreparedFeature, ...]
]


def _selected(
    rows: tuple[PreparedFeature, ...], at: datetime, selector: FeatureSelector | None
) -> tuple[PreparedFeature, ...]:
    if selector is None:
        return rows
    originals = {item.model_dump_json() for item in rows}
    result = selector(rows, at)
    if any(item.model_dump_json() not in originals for item in result):
        raise ValueError("信息集选择器不能伪造或改写查询原件。")
    return result


class PrepareStage:
    def __init__(
        self,
        feature_store: FeatureStore,
        *,
        feature_types: tuple[str, ...] = ("kline_1m", "funding_rate", "oi"),
        extra_freezer: Callable[[StageContext], None] | None = None,
        feature_selector: FeatureSelector | None = None,
    ) -> None:
        if (
            not feature_types
            or len(set(feature_types)) != len(feature_types)
            or any(not value.strip() for value in feature_types)
        ):
            raise ValueError("所需特征类型必须非空且不重复。")
        self.feature_store = feature_store
        self.feature_types = feature_types
        self.extra_freezer = extra_freezer
        self.feature_selector = feature_selector

    async def execute(self, context: StageContext) -> StageResult:
        return self._prepare(context)

    async def resume(self, context: StageContext) -> StageResult:
        return self._prepare(context)

    def _prepare(self, context: StageContext) -> StageResult:
        if "prepared" in context.run.checkpoint:
            prepared = self._restore(context.run)
        else:
            prepared = self._freeze(context.run)
            context.save_checkpoint(
                {
                    **context.run.checkpoint,
                    "prepared": cast(dict[str, JsonValue], prepared.model_dump(mode="json")),
                }
            )
        if prepared.missing_feature_types:
            raise CoreError(
                ErrorCode.FEATURE_NOT_FOUND,
                "冻结信息集缺少所需特征。",
                run_id=context.run.run_id,
                as_of=context.run.as_of.isoformat(),
                missing_feature_types=prepared.missing_feature_types,
            )
        if self.extra_freezer is not None:
            self.extra_freezer(context)
        return StageResult(context.run.checkpoint, ResearchStage.EVIDENCE)

    def _freeze(self, run: ResearchRun) -> PreparedInformationSet:
        raw = self.feature_store.get_features_as_of(run.symbol, run.as_of, list(self.feature_types))
        try:
            converted = tuple(
                PreparedFeature.model_validate(
                    {
                        "feature_type": item.feature_type,
                        "symbol": item.symbol,
                        "known_at": item.known_at,
                        "data": item.data,
                        "source_id": item.source_id,
                    }
                )
                for item in raw
            )
            selected = _selected(
                tuple(item for item in converted if item.known_at < run.as_of),
                run.as_of,
                self.feature_selector,
            )
            present = {item.feature_type for item in selected}
            if present - set(self.feature_types):
                raise ValueError("特征查询返回未请求类型。")
            return PreparedInformationSet.model_validate(
                {
                    "run_id": run.run_id,
                    "symbol": run.symbol,
                    "horizon": run.horizon,
                    "as_of": run.as_of,
                    "features": selected,
                    "missing_feature_types": tuple(
                        kind for kind in self.feature_types if kind not in present
                    ),
                }
            )
        except (ValidationError, ValueError) as error:
            raise CoreError(
                ErrorCode.FEATURE_NOT_FOUND,
                "特征不符合冻结信息集契约。",
                run_id=run.run_id,
                reason="invalid_feature_boundary",
            ) from error

    def _restore(self, run: ResearchRun) -> PreparedInformationSet:
        try:
            prepared = PreparedInformationSet.model_validate_json(
                json.dumps(
                    run.checkpoint["prepared"],
                    ensure_ascii=False,
                    allow_nan=False,
                )
            )
            if (prepared.run_id, prepared.symbol, prepared.horizon, prepared.as_of) != (
                run.run_id,
                run.symbol,
                run.horizon,
                run.as_of,
            ):
                raise ValueError("冻结信息集与研究身份或时点不一致。")
            present = {item.feature_type for item in prepared.features}
            missing = tuple(kind for kind in self.feature_types if kind not in present)
            if present - set(self.feature_types) or prepared.missing_feature_types != missing:
                raise ValueError("冻结信息集与所需类型配置不一致。")
            return prepared
        except (ValidationError, ValueError, TypeError) as error:
            raise CoreError(
                ErrorCode.STAGE_TRANSITION_INVALID,
                "已冻结信息集无效，拒绝重新采集覆盖。",
                run_id=run.run_id,
                reason="prepared_checkpoint_invalid",
            ) from error
