"""选取真实联合分布的medoid，不把相关边际相乘或修改原p/q。"""

from decimal import ROUND_FLOOR, Decimal, DecimalException, localcontext

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate_models import DECIMAL_CONTEXT
from packages.core_v3.forecast.event_probability_models import (
    DIRECTIONS,
    ROLES,
    DirectionMass,
    EventForecast,
    EventMath,
    EventProbabilityView,
    JointProbability,
    ProbabilityTriple,
    ScenarioPartition,
)


def _joint(view: EventProbabilityView) -> tuple[JointProbability, ...]:
    return tuple(
        JointProbability(
            scenario_id=row.scenario_id,
            up=format(Decimal(row.p) * Decimal(row.q.up), ".12f"),
            down=format(Decimal(row.p) * Decimal(row.q.down), ".12f"),
            neutral=format(Decimal(row.p) * Decimal(row.q.neutral), ".12f"),
        )
        for row in view.scenarios
    )


def _distance(left: tuple[JointProbability, ...], right: tuple[JointProbability, ...]) -> Decimal:
    return sum(
        (
            abs(Decimal(getattr(a, key)) - Decimal(getattr(b, key)))
            for a, b in zip(left, right, strict=True)
            for key in DIRECTIONS
        ),
        Decimal(0),
    )


def _display(mass: DirectionMass) -> ProbabilityTriple:
    scaled = [Decimal(getattr(mass, key)) * 1_000_000 for key in DIRECTIONS]
    units = [value.to_integral_value(rounding=ROUND_FLOOR) for value in scaled]
    order = sorted(range(3), key=lambda index: (-(scaled[index] - units[index]), index))
    for index in order[: int(1_000_000 - sum(units, Decimal(0)))]:
        units[index] += 1
    return ProbabilityTriple(
        up=format(units[0] / 1_000_000, ".6f"),
        down=format(units[1] / 1_000_000, ".6f"),
        neutral=format(units[2] / 1_000_000, ".6f"),
    )


def summarize_event_views(
    partition: ScenarioPartition, views: tuple[EventProbabilityView, ...]
) -> EventMath:
    partition = ScenarioPartition.model_validate(
        partition.model_dump(mode="python", warnings="error")
    )
    checked = tuple(
        EventProbabilityView.model_validate(view.model_dump(mode="python", warnings="error"))
        for view in views
    )
    if len(checked) != 3 or {view.role for view in checked} != set(ROLES):
        raise ValueError("事件概率需要三个不同角色的完整分布。")
    ids = tuple(row.scenario_id for row in partition.scenarios)
    if any(tuple(row.scenario_id for row in view.scenarios) != ids for view in checked):
        raise ValueError("三个视角必须使用事前同一个完整联合分区。")
    ordered = tuple(next(view for view in checked if view.role == role) for role in ROLES)
    with localcontext(DECIMAL_CONTEXT):
        joints = tuple(_joint(view) for view in ordered)
        scores = [
            sum((_distance(joint, other) for other in joints), Decimal(0)) for joint in joints
        ]
        selected = min(range(3), key=lambda index: (scores[index], index))
        joint = joints[selected]
        mass = DirectionMass.model_validate(
            {
                key: format(sum((Decimal(getattr(row, key)) for row in joint), Decimal(0)), ".12f")
                for key in DIRECTIONS
            }
        )
        shared = set(ordered[0].source_ids).intersection(*(set(v.source_ids) for v in ordered[1:]))
        return EventMath(
            selected_role=ordered[selected].role,
            scenarios=ordered[selected].scenarios,
            joint=joint,
            probabilities=mass,
            display_probabilities=_display(mass),
            shared_source_ids=tuple(sorted(shared)),
            disagreement=format(max(_distance(a, b) for a in joints for b in joints) / 2, ".12f"),
        )


def build_event_forecast(
    partition: ScenarioPartition, views: tuple[EventProbabilityView, ...]
) -> EventForecast:
    try:
        result = summarize_event_views(partition, views)
        return EventForecast(**result.model_dump(mode="python"), partition=partition, views=views)
    except (ValueError, TypeError, DecimalException) as error:
        raise CoreError(
            ErrorCode.PROBABILITY_SUM_INVALID,
            "事件联合概率或来源声明无法核验。",
            reason="event_probability_invalid",
        ) from error
