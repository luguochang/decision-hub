"""理论多空方案保留推导、来源和时钟，不声称实际成交或路径概率。"""

from datetime import datetime
from typing import Literal, Self, cast

from pydantic import (
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

from packages.core_v3.forecast.aggregation_models import ForecastAggregate
from packages.core_v3.forecast.base_rate_models import BaseRateModel, decimal_text, utc
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.plan_activation import build_activation
from packages.core_v3.forecast.plan_activation_models import PlanActivation
from packages.core_v3.forecast.plan_cost_models import PlanCostInputs
from packages.core_v3.forecast.plan_math import (
    geometry,
    number,
    scenario_values,
    settlement_schedule,
)
from packages.core_v3.forecast.plan_policy import (
    REVIEWED_RELEASE,
    PlanVersion,
    plan_geometry_label,
    plan_labels,
    plan_requires_audit,
)
from packages.core_v3.horizons import Horizon

type Side = Literal["long", "short"]
type Selection = Literal["long", "short", "watch"]
type WatchReason = Literal[
    "neutral_or_tied_direction", "invalid_price_geometry", "nonpositive_net_target"
]

RELEASE_REQUIREMENTS: dict[WatchReason, str] = {
    "neutral_or_tied_direction": "重新研究并获得唯一占优的上涨或下跌方向",
    "invalid_price_geometry": "重新研究并获得严格正的有效止损止盈价距",
    "nonpositive_net_target": "重新研究并使所选侧含成本目标情景净值转正",
}


class TimedModel(BaseRateModel):
    @field_validator(
        "holding_until",
        "valid_from",
        "expires_at",
        "first_settlement",
        "last_settlement",
        "as_of",
        "target_end",
        "reference_at",
        "reference_known_at",
        check_fields=False,
    )
    @classmethod
    def utc_time(cls, value: datetime | None) -> datetime | None:
        return None if value is None else utc(value)


class ExitScenario(TimedModel):
    exit_price: str
    gross_return: str
    taker_cost: str
    signed_funding_estimate: str
    net_return: str
    holding_until: datetime


class PriceTimeTrigger(TimedModel):
    valid_from: datetime
    expires_at: datetime
    lower_price: str
    lower_inclusive: bool
    upper_price: str
    upper_inclusive: bool
    expires_at_inclusive: Literal[False] = False

    @field_validator("expires_at_inclusive", mode="before")
    @classmethod
    def exact_expiry_flag(cls, value: object) -> bool:
        if type(value) is not bool or value is not False:
            raise ValueError("触发时钟严格早于到期，不接受数字替代布尔标记。")
        return value


class PlanInvalidation(TimedModel):
    stop_operator: Literal["le", "ge"]
    stop_price: str
    expires_at: datetime
    unentered_expiry: Literal["cancel"] = "cancel"
    entered_expiry: Literal["exit"] = "exit"


class SidePlan(BaseRateModel):
    side: Side
    entry_price: str
    stop_price: str
    target_price: str
    geometry_valid: bool
    stop_scenario: ExitScenario | None
    target_scenario: ExitScenario | None
    trigger: PriceTimeTrigger | None
    invalidation: PlanInvalidation | None


class FundingProjection(TimedModel):
    funding_rate: str
    interval_microseconds: int = Field(gt=0)
    settlement_count: int = Field(ge=0)
    first_settlement: datetime | None
    last_settlement: datetime | None
    published_time_count: int = Field(ge=0)
    projected_time_count: int = Field(ge=0)
    basis: Literal["frozen_indicative_rate_on_entry_notional"] = (
        "frozen_indicative_rate_on_entry_notional"
    )
    clock_count_label: Literal["已公布结算时钟计数不代表独立资金费报价，其余时钟按原周期延伸"] = (
        "已公布结算时钟计数不代表独立资金费报价，其余时钟按原周期延伸"
    )
    projection_label: Literal["全部结算沿用同一冻结预估费率，非后续独立报价或实际结算成本"] = (
        "全部结算沿用同一冻结预估费率，非后续独立报价或实际结算成本"
    )


def funding_projection(costs: PlanCostInputs) -> FundingProjection:
    quote = costs.quote
    schedule = settlement_schedule(
        costs.as_of, costs.target_end, quote.funding_time, quote.next_funding_time
    )
    return FundingProjection(
        funding_rate=quote.funding_rate,
        interval_microseconds=schedule.interval_microseconds,
        settlement_count=schedule.count,
        first_settlement=schedule.first,
        last_settlement=schedule.last,
        published_time_count=schedule.quoted_count,
        projected_time_count=schedule.projected_count,
    )


def _scenario(
    entry: str, exit_price: str, side: Side, costs: PlanCostInputs, count: int
) -> ExitScenario:
    values = scenario_values(
        number(entry),
        number(exit_price),
        side,
        number(costs.policy.taker_entry_rate),
        number(costs.policy.taker_exit_rate),
        number(costs.quote.funding_rate),
        count,
    )
    return ExitScenario(
        exit_price=exit_price,
        gross_return=decimal_text(values.gross),
        taker_cost=decimal_text(values.fee),
        signed_funding_estimate=decimal_text(values.funding),
        net_return=decimal_text(values.net),
        holding_until=costs.target_end,
    )


def side_plan(
    forecast: ForecastAggregate, costs: PlanCostInputs, funding: FundingProjection, side: Side
) -> SidePlan:
    entry, quantiles = forecast.reference_price, forecast.base_rate.return_abs_quantiles
    stop_ratio, target_ratio = number(quantiles["q50"]), number(quantiles["q90"])
    if not 0 <= stop_ratio <= target_ratio:
        raise ValueError("历史绝对收益分位数须非负且递增。")
    shape = geometry(number(entry), stop_ratio, target_ratio, side)
    stop, target = decimal_text(shape.stop), decimal_text(shape.target)
    trigger = (
        PriceTimeTrigger(
            valid_from=forecast.as_of,
            expires_at=forecast.target_end,
            lower_price=stop if side == "long" else entry,
            lower_inclusive=side == "short",
            upper_price=entry if side == "long" else stop,
            upper_inclusive=side == "long",
        )
        if shape.valid
        else None
    )
    return SidePlan(
        side=side,
        entry_price=entry,
        stop_price=stop,
        target_price=target,
        geometry_valid=shape.valid,
        stop_scenario=_scenario(entry, stop, side, costs, funding.settlement_count)
        if shape.valid
        else None,
        target_scenario=_scenario(entry, target, side, costs, funding.settlement_count)
        if shape.valid
        else None,
        trigger=trigger,
        invalidation=PlanInvalidation(
            stop_operator="le" if side == "long" else "ge",
            stop_price=stop,
            expires_at=forecast.target_end,
        )
        if shape.valid
        else None,
    )


def select_side(
    forecast: ForecastAggregate,
    long: SidePlan,
    short: SidePlan,
    *,
    schema_version: PlanVersion = 1,
) -> tuple[Selection, tuple[WatchReason, ...], tuple[str, ...]]:
    probabilities = forecast.probabilities
    leaders = [key for key, value in probabilities.items() if value == max(probabilities.values())]
    preferred: Side | None = (
        "long" if leaders == ["up"] else "short" if leaders == ["down"] else None
    )
    reasons: list[WatchReason] = []
    if preferred is None:
        reasons.append("neutral_or_tied_direction")
    if not long.geometry_valid or not short.geometry_valid:
        reasons.append("invalid_price_geometry")
    chosen = long if preferred == "long" else short
    if preferred and not reasons and chosen.target_scenario is not None:
        if number(chosen.target_scenario.net_return) <= 0:
            reasons.append("nonpositive_net_target")
    selected: Selection = preferred if preferred and not reasons else "watch"
    release = tuple(RELEASE_REQUIREMENTS[reason] for reason in reasons)
    if selected == "watch" and plan_requires_audit(schema_version):
        release += REVIEWED_RELEASE
    return selected, tuple(reasons), release


class PlanBundle(TimedModel):
    schema_version: PlanVersion = 1
    run_id: str
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Horizon
    as_of: datetime
    target_end: datetime
    reference_price: str
    reference_at: datetime
    reference_known_at: datetime
    reference_source_id: str
    inputs_sha256: str
    forecast_sha256: str
    cost_inputs_sha256: str
    forecast: ForecastAggregate
    costs: PlanCostInputs
    long: SidePlan
    short: SidePlan
    funding: FundingProjection
    selected_side: Selection
    watch_reasons: tuple[WatchReason, ...]
    release_conditions: tuple[str, ...]
    expected_value: None = None
    stop_hit_probability: None = None
    take_profit_hit_probability: None = None
    geometry_rule: Literal["endpoint_abs_q50_q90_v1"] = "endpoint_abs_q50_q90_v1"
    geometry_label: str = "4h绝对终点收益价距工程规则，非首次触达分位"
    sizing_basis: Literal["每1 USDT入场名义，非实际仓位"] = "每1 USDT入场名义，非实际仓位"
    price_status: str = "理论未按tick/lot取整，非可下单报价"
    scenario_clock: str = "假设as_of按参考价入场并持有至target_end，非预计触达时刻"
    activation: PlanActivation | None = None

    @model_serializer(mode="wrap")
    def serialize_version(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        data = cast(dict[str, object], handler(self))
        if self.schema_version < 4:
            data.pop("activation", None)
        return data

    @model_validator(mode="after")
    def identity_and_sources(self) -> Self:
        if self.schema_version != 4 and (self.horizon == "4h") != (self.schema_version in (1, 2)):
            raise ValueError("旧方案v1/v2仅支持4h，长周期须显式采用v3。")
        if self.geometry_label != plan_geometry_label(self.horizon):
            raise ValueError("方案价距说明必须对应各自期限收益分位数。")
        expected = self.run_id, self.symbol, self.horizon, self.as_of, self.target_end
        if any(
            (item.run_id, item.symbol, item.horizon, item.as_of, item.target_end) != expected
            for item in (self.forecast, self.costs)
        ):
            raise ValueError("方案、预测和成本须属于同一冻结研究。")
        reference = (
            self.reference_price,
            self.reference_at,
            self.reference_known_at,
            self.reference_source_id,
        )
        forecast_reference = (
            self.forecast.reference_price,
            self.forecast.reference_at,
            self.forecast.reference_known_at,
            self.forecast.reference_source_id,
        )
        if reference != forecast_reference:
            raise ValueError("方案参考行情不能脱离冻结预测。")
        if (
            self.inputs_sha256 != self.forecast.inputs_sha256
            or self.forecast_sha256 != digest(self.forecast.model_dump(mode="json"))
            or self.cost_inputs_sha256 != self.costs.manifest_sha256
        ):
            raise ValueError("方案来源指纹不一致。")
        return self

    @model_validator(mode="after")
    def derived_values(self) -> Self:
        if (self.price_status, self.scenario_clock) != plan_labels(self.schema_version):
            raise ValueError("方案执行边界说明须与契约版本一致。")
        funding = funding_projection(self.costs)
        long = side_plan(self.forecast, self.costs, funding, "long")
        short = side_plan(self.forecast, self.costs, funding, "short")
        if (self.funding, self.long, self.short) != (funding, long, short):
            raise ValueError("方案情景、触发或结算投影与冻结输入不一致。")
        if (self.selected_side, self.watch_reasons, self.release_conditions) != select_side(
            self.forecast, long, short, schema_version=self.schema_version
        ):
            raise ValueError("方案方向或观望解除条件与程序规则不一致。")
        if self.schema_version < 4:
            if self.activation is not None:
                raise ValueError("旧方案不能附加新激活契约或改变原件序列化。")
        elif self.activation != build_activation(
            self.forecast, self.costs, long, short, self.selected_side
        ):
            raise ValueError("激活契约必须由同一冻结来源、候选选择与全侧前置条件重算。")
        return self
