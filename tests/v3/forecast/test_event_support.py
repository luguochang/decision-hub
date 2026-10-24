"""明确合成的CPI情景/时钟；不代表真实来源或模型原答。"""

from datetime import UTC, datetime
from itertools import product

from packages.core_v3.forecast.event_probability_models import (
    EventProbabilityView,
    ProbabilityTriple,
    ScenarioDefinition,
    ScenarioPartition,
    ScenarioProbability,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)
METRICS = ("cpi_headline_mom", "cpi_core_mom")
RELATIONS = ("above_consensus", "in_line_numeric", "below_consensus")


def partition() -> ScenarioPartition:
    other = tuple(
        x
        for x in product(RELATIONS, repeat=2)
        if x not in ((RELATIONS[0],) * 2, (RELATIONS[2],) * 2)
    )
    return ScenarioPartition.model_validate(
        {
            "metric_ids": METRICS,
            "scenarios": (
                {"scenario_id": "both_above", "atoms": ((RELATIONS[0],) * 2,)},
                {"scenario_id": "both_below", "atoms": ((RELATIONS[2],) * 2,)},
                {"scenario_id": "other", "atoms": other},
            ),
        }
    )


def view(role: str = "macro") -> EventProbabilityView:
    rows = (
        ("both_above", "0.300000", ("0.200000", "0.600000", "0.200000")),
        ("both_below", "0.400000", ("0.300000", "0.200000", "0.500000")),
        ("other", "0.300000", ("0.600000", "0.100000", "0.300000")),
    )
    return EventProbabilityView.model_validate(
        {
            "role": role,
            "scenarios": tuple(
                ScenarioProbability(
                    scenario_id=identity,
                    p=p,
                    q=ProbabilityTriple(up=q[0], down=q[1], neutral=q[2]),
                )
                for identity, p, q in rows
            ),
            "source_ids": ("synthetic:shared-source",),
        }
    )


def views() -> tuple[EventProbabilityView, ...]:
    return tuple(view(role) for role in ("macro", "flow", "skeptic"))


def definition(identity: str, atoms: tuple[tuple[str, ...], ...]) -> ScenarioDefinition:
    return ScenarioDefinition.model_validate({"scenario_id": identity, "atoms": atoms})
