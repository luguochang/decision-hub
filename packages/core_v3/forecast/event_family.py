"""首个CPI pack不回退其它事件族；目标未来价格始终未知。"""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal, Self

from pydantic import model_validator

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate_models import utc
from packages.core_v3.forecast.causal_graph_models import (
    CausalTemplate,
    EvidenceReference,
    UnverifiedEventModel,
)
from packages.core_v3.forecast.event_probability_models import Relation, ScenarioPartition
from packages.core_v3.horizons import Horizon, horizon_hours, parse_horizon

type Symbol = Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]


class CpiPack(UnverifiedEventModel):
    schema_version: Literal[1] = 1
    pack_id: Literal["cpi_mom_v1"] = "cpi_mom_v1"
    family: Literal["CPI"] = "CPI"
    version: Literal[1] = 1
    metric_ids: tuple[Literal["cpi_headline_mom"], Literal["cpi_core_mom"]]
    statistical_bases: tuple[Literal["headline_mom"], Literal["core_mom"]]
    seasonal_adjustment: Literal["SA"]
    unit: Literal["percent"]
    phase: Literal["initial"]
    known_at: datetime | None = None
    primary_refs: tuple[EvidenceReference, ...] = ()
    partition: ScenarioPartition
    template: CausalTemplate

    @model_validator(mode="after")
    def fixed_metrics(self) -> Self:
        if self.partition.metric_ids != self.metric_ids:
            raise ValueError("CPI两轴必须与完整联合分区相同。")
        return self


class EventDirectionTarget(UnverifiedEventModel):
    schema_version: Literal[1] = 1
    symbol: Symbol
    horizon: Horizon
    scheduled_at: datetime
    pre_cutoff: datetime
    reference_rule: Literal["release_last_completed_1m_close_v1"] = (
        "release_last_completed_1m_close_v1"
    )
    reference_open_at: datetime
    reference_close_at: datetime
    target_end: datetime
    neutral_threshold: Literal["0.005"] = "0.005"
    reference_price: None = None
    reference_observation_id: None = None

    @model_validator(mode="after")
    def exact_target(self) -> Self:
        if (
            self.pre_cutoff >= self.scheduled_at
            or self.scheduled_at.second
            or self.scheduled_at.microsecond
            or self.reference_open_at != self.scheduled_at - timedelta(minutes=1)
            or self.reference_close_at != self.scheduled_at
            or self.target_end != self.scheduled_at + timedelta(hours=horizon_hours(self.horizon))
        ):
            raise ValueError("事件目标必须是公布边界完整分钟至公布+H，不是事前asof+H。")
        return self


def load_cpi_pack() -> CpiPack:
    path = Path(__file__).with_name("event_templates") / "cpi.json"
    return CpiPack.model_validate_json(path.read_bytes())


def build_event_target(
    *, symbol: Symbol, horizon: object, scheduled_at: datetime, pre_cutoff: datetime
) -> EventDirectionTarget:
    try:
        scheduled = utc(scheduled_at)
        selected = parse_horizon(horizon)
        return EventDirectionTarget(
            symbol=symbol,
            horizon=selected,
            scheduled_at=scheduled,
            pre_cutoff=pre_cutoff,
            reference_open_at=scheduled - timedelta(minutes=1),
            reference_close_at=scheduled,
            target_end=scheduled + timedelta(hours=horizon_hours(selected)),
        )
    except (ValueError, TypeError) as error:
        raise CoreError(
            ErrorCode.STAGE_TRANSITION_INVALID,
            "事件目标时点或期限不合法。",
            reason="event_target_invalid",
        ) from error


def match_scenario(partition: ScenarioPartition, relations: tuple[str | None, ...]) -> str | None:
    try:
        partition = ScenarioPartition.model_validate(
            partition.model_dump(mode="python", warnings="error")
        )
        if len(relations) != len(partition.metric_ids):
            raise ValueError("情景必须包含全部指标。")
        if any(item is None for item in relations):
            return None
        allowed: tuple[Relation, ...] = ("above_consensus", "in_line_numeric", "below_consensus")
        if any(item not in allowed for item in relations):
            raise ValueError("情景关系没有明确证明。")
        return next(
            scenario.scenario_id for scenario in partition.scenarios if relations in scenario.atoms
        )
    except (ValueError, TypeError, StopIteration) as error:
        raise CoreError(
            ErrorCode.STAGE_TRANSITION_INVALID,
            "事件情景分区或完整向量不一致。",
            reason="event_scenario_identity_invalid",
        ) from error
