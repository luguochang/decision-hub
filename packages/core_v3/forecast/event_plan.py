"""q的数值领先只解释研究假设，A层没有真实因果/原生证明/执行成本。"""

import hashlib
from decimal import Decimal

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate_models import Direction, canonical_bytes
from packages.core_v3.forecast.causal_graph_models import CausalAssessment, UnverifiedEventModel
from packages.core_v3.forecast.event_family import EventDirectionTarget
from packages.core_v3.forecast.event_plan_models import (
    EventCandidate,
    EventPlan,
    EventPlanMath,
    EventSourceBinding,
)
from packages.core_v3.forecast.event_probability_models import (
    EventForecast,
    ProbabilityTriple,
)

WATCH = (
    "native_forecast_proof_unverified",
    "conditional_probability_target_not_verified",
    "causal_source_identity_not_verified",
    "causal_graph_not_established",
    "market_anchor_missing",
    "cost_inputs_not_verified",
    "execution_authorization_absent",
)
RELEASE = (
    "new_event_originals_and_current_head",
    "causal_checks_and_counterevidence",
    "probability_target_and_native_proof",
    "market_anchor_difference",
    "new_research_and_independent_review",
    "actual_entry_and_exit_clock",
    "instrument_quantity_and_margin",
    "actual_fee_and_funding",
    "explicit_paper_confirmation",
    "protection_verification",
)


def _fingerprint(model: UnverifiedEventModel) -> str:
    return hashlib.sha256(
        canonical_bytes(model.model_dump(mode="json", warnings="error"))
    ).hexdigest()


def _leader(q: ProbabilityTriple) -> Direction | None:
    order: tuple[Direction, ...] = ("up", "down", "neutral")
    peak = max(Decimal(getattr(q, key)) for key in order)
    leaders: list[Direction] = [key for key in order if Decimal(getattr(q, key)) == peak]
    return leaders[0] if len(leaders) == 1 else None


def plan_values(
    forecast: EventForecast, causal: CausalAssessment, target: EventDirectionTarget
) -> EventPlanMath:
    forecast = EventForecast.model_validate(forecast.model_dump(mode="python", warnings="error"))
    causal = CausalAssessment.model_validate(causal.model_dump(mode="python", warnings="error"))
    target = EventDirectionTarget.model_validate(target.model_dump(mode="python", warnings="error"))
    if causal.cutoff != target.pre_cutoff or causal.cutoff >= target.scheduled_at:
        raise ValueError("不能把事后因果观察回填事前候选。")
    if forecast.partition.metric_ids != ("cpi_headline_mom", "cpi_core_mom"):
        raise ValueError("首版候选只接CPI精确两轴分区，不回退其它事件族。")
    return EventPlanMath(
        candidates=tuple(
            EventCandidate(
                scenario_id=row.scenario_id,
                p=row.p,
                directional_leader=_leader(row.q),
                continue_watch=WATCH + (("zero_prior_scenario",) if Decimal(row.p) == 0 else ()),
                release_requirements=RELEASE,
                explanation="条件概率的数值领先只是一项未校准研究假设；来源、原生证明、因果与执行核验未完成，继续观望。",
            )
            for row in forecast.scenarios
        ),
        source_binding=EventSourceBinding(
            forecast_sha256=_fingerprint(forecast),
            causal_sha256=_fingerprint(causal),
            target_sha256=_fingerprint(target),
        ),
    )


def build_event_plan(
    forecast: EventForecast, causal: CausalAssessment, target: EventDirectionTarget
) -> EventPlan:
    try:
        forecast = EventForecast.model_validate(
            forecast.model_dump(mode="python", warnings="error")
        )
        causal = CausalAssessment.model_validate(causal.model_dump(mode="python", warnings="error"))
        target = EventDirectionTarget.model_validate(
            target.model_dump(mode="python", warnings="error")
        )
        computed = plan_values(forecast, causal, target)
        return EventPlan(
            **computed.model_dump(mode="python"), forecast=forecast, causal=causal, target=target
        )
    except (ValueError, TypeError) as error:
        raise CoreError(
            ErrorCode.STAGE_TRANSITION_INVALID,
            "事件候选输入或事前时点不一致。",
            reason="event_plan_input_invalid",
        ) from error
