"""纯事件候选固定未激活，不能伪装普通Plan或执行许可。"""

from typing import Literal, Self

from pydantic import model_validator

from packages.core_v3.forecast.base_rate_models import Direction
from packages.core_v3.forecast.causal_graph_models import (
    CausalAssessment,
    Sha256,
    UnverifiedEventModel,
)
from packages.core_v3.forecast.event_family import EventDirectionTarget
from packages.core_v3.forecast.event_probability_models import EventForecast, Probability6


class EventSourceBinding(UnverifiedEventModel):
    forecast_sha256: Sha256
    causal_sha256: Sha256
    target_sha256: Sha256


class EventCandidate(UnverifiedEventModel):
    scenario_id: str
    p: Probability6
    directional_leader: Direction | None
    selected_side: Literal["watch"] = "watch"
    status: Literal["research_only"] = "research_only"
    state: Literal["unactivated"] = "unactivated"
    execution_authorized: Literal[False] = False
    price_trigger_authorizes: Literal[False] = False
    entry_price: None = None
    stop_price: None = None
    take_profit: None = None
    fee_rate: None = None
    funding_rate: None = None
    continue_watch: tuple[str, ...]
    release_requirements: tuple[str, ...]
    explanation: str


class EventPlanMath(UnverifiedEventModel):
    candidates: tuple[EventCandidate, ...]
    source_binding: EventSourceBinding
    state: Literal["hold"] = "hold"
    execution_authorized: Literal[False] = False
    probability_target_status: Literal["unverified"] = "unverified"


class EventPlan(EventPlanMath):
    schema_version: Literal[1] = 1
    forecast: EventForecast
    causal: CausalAssessment
    target: EventDirectionTarget

    @model_validator(mode="after")
    def derived_fields(self) -> Self:
        from packages.core_v3.forecast.event_plan import plan_values

        expected = plan_values(self.forecast, self.causal, self.target)
        actual = EventPlanMath.model_validate(
            self.model_dump(
                mode="python",
                warnings="error",
                exclude={"forecast", "causal", "target", "schema_version"},
            )
        )
        if actual != expected:
            raise ValueError("候选、来源指纹与未激活前置必须从原输入重算。")
        return self
