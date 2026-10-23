"""三视角产物保留原判断和算法，不将聚合误称为校准。"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
from itertools import combinations
from typing import Literal, Self, cast

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from packages.core_v3.forecast.base_rate_models import (
    DECIMAL_CONTEXT,
    Direction,
    Regime,
    canonical_bytes,
    utc,
)
from packages.core_v3.forecast.bindings import FORECAST_ROLES
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.llm_models import ForecastView
from packages.core_v3.forecast.long_window_models import validate_long_window_binding
from packages.core_v3.forecast.probabilities import DIRECTIONS, normalize_probabilities
from packages.core_v3.horizons import Horizon, horizon_hours
from packages.core_v3.research.evidence_models import EvidenceItem
from packages.core_v3.research.state_machine import JsonValue


@dataclass(frozen=True)
class AggregationNumbers:
    medians: dict[Direction, float]
    mass: float
    probabilities: dict[Direction, float]
    disagreement: float


def aggregation_numbers(views: Sequence[ForecastView]) -> AggregationNumbers:
    with localcontext(DECIMAL_CONTEXT):
        medians = {
            key: sorted(Decimal(str(view.probabilities[key])) for view in views)[1]
            for key in DIRECTIONS
        }
        disagreement = max(
            sum(
                (
                    abs(
                        Decimal(str(first.probabilities[key]))
                        - Decimal(str(second.probabilities[key]))
                    )
                    for key in DIRECTIONS
                ),
                Decimal(0),
            )
            / 2
            for first, second in combinations(views, 2)
        )
        return AggregationNumbers(
            {key: float(medians[key]) for key in DIRECTIONS},
            float(sum(medians.values())),
            normalize_probabilities(medians),
            float(disagreement),
        )


class AggregateModel(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)

    @field_validator("calibrated", mode="before", check_fields=False)
    @classmethod
    def uncalibrated(cls, value: object) -> bool:
        if type(value) is not bool or value is not False:
            raise ValueError("研究估计与经验基率尚未校准。")
        return value


class ForecastBaseRateSummary(AggregateModel):
    probabilities: dict[Direction, float]
    counts: dict[Direction, int]
    matched_count: int
    current_regime: Regime
    return_abs_quantiles: dict[str, str]
    window_start: datetime
    observed_start: datetime
    observed_end: datetime
    latest_known_at: datetime
    manifest_sha256: str
    config_sha256: str
    result_sha256: str
    calibrated: Literal[False] = False
    calibration_label: Literal["经验频率，未校准"] = "经验频率，未校准"

    @field_validator("window_start", "observed_start", "observed_end", "latest_known_at")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc(value)

    @model_validator(mode="after")
    def valid_counts(self) -> Self:
        if (
            set(self.counts) != set(DIRECTIONS)
            or self.matched_count < 60
            or any(value < 0 for value in self.counts.values())
            or sum(self.counts.values()) != self.matched_count
        ):
            raise ValueError("基率摘要必须保留真实完整计数与匹配样本。")
        with localcontext(DECIMAL_CONTEXT):
            frequencies = {
                key: Decimal(self.counts[key]) / Decimal(self.matched_count) for key in DIRECTIONS
            }
            if self.probabilities != normalize_probabilities(frequencies):
                raise ValueError("基率概率必须来自匹配样本的计数。")
        return self


class ForecastAggregate(AggregateModel):
    schema_version: Literal[1] = 1
    run_id: str
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Horizon = "4h"
    as_of: datetime
    target_end: datetime
    reference_price: str
    reference_at: datetime
    reference_known_at: datetime
    reference_source_id: str
    inputs_sha256: str
    input_manifest: dict[str, JsonValue]
    materials: dict[str, JsonValue]
    views: tuple[ForecastView, ForecastView, ForecastView]
    base_rate: ForecastBaseRateSummary
    coordinate_medians: dict[Direction, float]
    median_mass: float
    probabilities: dict[Direction, float]
    disagreement: float
    aggregation_method: Literal["coordinate_median_normalized"] = "coordinate_median_normalized"
    disagreement_metric: Literal["max_pairwise_total_variation"] = "max_pairwise_total_variation"
    disagreement_formula: Literal["max(sum(abs(p_i-p_j))/2)"] = "max(sum(abs(p_i-p_j))/2)"
    market_anchor: None = None
    calibrator: None = None
    calibrated: Literal[False] = False
    calibration_label: Literal["研究估计，未校准"] = "研究估计，未校准"

    @field_validator("schema_version", mode="before")
    @classmethod
    def exact_version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise ValueError("聚合版本必须是整数1。")
        return value

    @field_validator("as_of", "target_end", "reference_at", "reference_known_at")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc(value)

    @model_validator(mode="after")
    def valid_aggregate(self) -> Self:
        if self.inputs_sha256 != digest(self.input_manifest):
            raise ValueError("共同输入清单与指纹不匹配。")
        if (
            self.target_end != self.as_of + timedelta(hours=horizon_hours(self.horizon))
            or not (self.reference_at <= self.reference_known_at < self.as_of)
            or not (
                self.base_rate.observed_start
                <= self.base_rate.observed_end
                <= self.base_rate.latest_known_at
                < self.as_of
                and self.base_rate.window_start <= self.base_rate.observed_end
                and self.base_rate.window_start < self.as_of
            )
        ):
            raise ValueError("预测时点与参考行情边界不合法。")
        if (
            tuple((view.view_key, view.role) for view in self.views) != FORECAST_ROLES
            or len({view.session_id for view in self.views}) != 3
            or len({view.request_id for view in self.views}) != 3
        ):
            raise ValueError("三个固定角色必须来自独立会话与请求。")
        identity = self.run_id, self.symbol, self.horizon, self.as_of, self.target_end
        reference = (
            self.reference_price,
            self.reference_at,
            self.reference_known_at,
            self.reference_source_id,
        )
        if any(
            (view.run_id, view.symbol, view.horizon, view.as_of, view.target_end) != identity
            or (
                view.reference_price,
                view.reference_at,
                view.reference_known_at,
                view.reference_source_id,
            )
            != reference
            or view.base_rate_probabilities != self.base_rate.probabilities
            for view in self.views
        ):
            raise ValueError("三视角必须属于同一冻结研究输入。")
        numbers = aggregation_numbers(self.views)
        if (self.coordinate_medians, self.median_mass, self.probabilities, self.disagreement) != (
            numbers.medians,
            numbers.mass,
            numbers.probabilities,
            numbers.disagreement,
        ):
            raise ValueError("聚合概率或分歧度与原视角不一致。")
        return self

    @model_validator(mode="after")
    def valid_view_bindings(self) -> Self:
        for binding in (self.input_manifest, self.materials):
            validate_long_window_binding(
                binding,
                run_id=self.run_id,
                symbol=self.symbol,
                horizon=self.horizon,
                as_of=self.as_of,
                target_end=self.target_end,
            )
        expected: dict[str, JsonValue] = {
            "run_id": self.run_id,
            "symbol": self.symbol,
            "horizon": self.horizon,
            "as_of": self.as_of.isoformat(),
            "target_end": self.target_end.isoformat(),
            "reference": {
                "price": self.reference_price,
                "at": self.reference_at.isoformat(),
                "known_at": self.reference_known_at.isoformat(),
                "source_id": self.reference_source_id,
            },
        }
        if any(self.materials.get(key) != value for key, value in expected.items()):
            raise ValueError("聚合身份与实际模型材料不一致。")
        for view in self.views:
            binding: dict[str, JsonValue] = {
                "forecast_inputs": self.input_manifest,
                "view_key": view.view_key,
                "role": view.role,
                "materials": self.materials,
            }
            if view.input_sha256 != digest(binding):
                raise ValueError("视角证明未绑定同一冻结输入和角色。")
        return self

    @model_validator(mode="after")
    def valid_provenance(self) -> Self:
        base = self.base_rate
        expected: dict[str, JsonValue] = {
            "probabilities": cast(dict[str, JsonValue], dict(base.probabilities)),
            "counts": cast(dict[str, JsonValue], dict(base.counts)),
            "matched_count": base.matched_count,
            "current_regime": base.current_regime,
            "return_abs_quantiles": cast(dict[str, JsonValue], dict(base.return_abs_quantiles)),
            "calibration_label": base.calibration_label,
            "manifest_sha256": base.manifest_sha256,
            "config_sha256": base.config_sha256,
        }
        if (
            self.materials.get("base_rate") != expected
            or self.input_manifest.get("base_rate_result_sha256") != base.result_sha256
        ):
            raise ValueError("基率摘要与实际模型材料或冻结结果指纹不一致。")
        values = self.materials.get("evidence")
        if not isinstance(values, list):
            raise ValueError("聚合必须保留本轮真实证据材料。")
        items = [EvidenceItem.model_validate_json(canonical_bytes(value)) for value in values]
        if (
            sum(item.role == "key" for item in items) < 3
            or not any(item.role == "counter" for item in items)
            or any(item.known_at >= self.as_of for item in items)
        ):
            raise ValueError("聚合证据至少3+1且必须严格早于研究时点。")
        sources = {item.source_id for item in items}
        if any(not set(view.evidence_source_ids) <= sources for view in self.views):
            raise ValueError("视角引用不能脱离本轮实际材料。")
        return self
