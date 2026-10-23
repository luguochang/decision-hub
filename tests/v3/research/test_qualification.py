"""合格研究纯判定，不冒充真实研究、报告持久化或 PC 验收。"""

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Literal, cast

import pytest

from packages.core_v3.research.qualification import QualificationInput, qualification_issues

DECISION_AT = datetime(2026, 10, 23, 12, tzinfo=UTC)
EARLIER = DECISION_AT - timedelta(microseconds=1)
Horizon = Literal["4h", "24h", "72h"]


@pytest.fixture
def qualified_input() -> QualificationInput:
    return QualificationInput(
        decision_at=DECISION_AT,
        known_ats=(EARLIER, DECISION_AT - timedelta(hours=2)),
        horizon="4h",
        forecast_horizon="4h",
        probability_distributions=({"up": 0.45, "down": 0.25, "neutral": 0.30},),
        key_evidence_count=3,
        counter_evidence_count=1,
        sources_traceable=True,
        plan_complete=True,
        independent_review_passed=True,
        report_persisted_and_readable=True,
    )


def test_six_satisfied_conditions_qualify(qualified_input: QualificationInput) -> None:
    assert qualification_issues(qualified_input) == ()


@pytest.mark.parametrize(
    "known_ats",
    [(), (DECISION_AT,), (DECISION_AT + timedelta(microseconds=1),), (EARLIER, DECISION_AT)],
)
def test_missing_or_nonprior_data_prevents_qualification(
    qualified_input: QualificationInput, known_ats: tuple[datetime, ...]
) -> None:
    issues = qualification_issues(replace(qualified_input, known_ats=known_ats))
    assert len(issues) == 1 and "时点" in issues[0]


@pytest.mark.parametrize("field", ["decision_at", "known_ats"])
def test_naive_timestamp_prevents_qualification(
    qualified_input: QualificationInput, field: str
) -> None:
    value = (
        replace(qualified_input, decision_at=DECISION_AT.replace(tzinfo=None))
        if field == "decision_at"
        else replace(qualified_input, known_ats=(EARLIER.replace(tzinfo=None),))
    )
    issues = qualification_issues(value)
    assert len(issues) == 1 and "时点" in issues[0]


def test_offset_timestamps_are_compared_as_utc_instants(
    qualified_input: QualificationInput,
) -> None:
    shanghai = timezone(timedelta(hours=8))
    value = replace(qualified_input, known_ats=(EARLIER.astimezone(shanghai),))
    assert qualification_issues(value) == ()
    value = replace(value, decision_at=DECISION_AT.astimezone(timezone(timedelta(hours=-4))))
    assert qualification_issues(value) == ()
    value = replace(value, known_ats=(DECISION_AT.astimezone(shanghai),))
    assert any("时点" in issue for issue in qualification_issues(value))


@pytest.mark.parametrize(
    "distributions",
    [
        (),
        ({},),
        ({"up": float("nan"), "down": 0.4, "neutral": 0.0},),
        ({"up": True, "down": False, "neutral": False},),
        ({"up": float("inf"), "down": 0.4, "neutral": 0.0},),
        ({"up": -float("inf"), "down": 0.4, "neutral": 0.0},),
        ({"up": -0.01, "down": 1.0, "neutral": 0.01},),
        ({"up": 1.01, "down": 0.0, "neutral": 0.0},),
        ({"up": 0.2, "down": 0.3, "neutral": 0.4},),
        ({"up": 0.5, "down": 0.5, "neutral": 0.000002},),
    ],
)
def test_invalid_probability_distribution_prevents_qualification(
    qualified_input: QualificationInput, distributions: tuple[Mapping[str, float], ...]
) -> None:
    issues = qualification_issues(replace(qualified_input, probability_distributions=distributions))
    assert len(issues) == 1 and "概率" in issues[0]


@pytest.mark.parametrize(
    "distribution",
    [
        {"up": 1.0, "down": 0.0, "neutral": 0.0},
        {"up": 0.333333, "down": 0.333333, "neutral": 0.333334},
        {"up": 0.5, "down": 0.4999995, "neutral": 0.0},
        {"up": 0.5, "down": 0.5000005, "neutral": 0.0},
    ],
)
def test_probability_endpoints_and_six_decimal_rounding_are_accepted(
    qualified_input: QualificationInput, distribution: Mapping[str, float]
) -> None:
    value = replace(qualified_input, probability_distributions=(distribution,))
    assert qualification_issues(value) == ()


@pytest.mark.parametrize(
    "distribution",
    [
        {"up": 0.333333, "down": 0.333333, "neutral": 0.333333},
        {"up": 0.5, "down": 0.499999, "neutral": 0.0},
        {"up": 0.5, "down": 0.500001, "neutral": 0.0},
    ],
)
def test_probability_sum_exactly_at_decimal_tolerance_boundary_qualifies(
    qualified_input: QualificationInput, distribution: Mapping[str, float]
) -> None:
    value = replace(qualified_input, probability_distributions=(distribution,))
    assert qualification_issues(value) == ()


@pytest.mark.parametrize("other_probability", [0.49999899999999997, 0.5000010000000001])
def test_probability_sum_just_outside_decimal_tolerance_prevents_qualification(
    qualified_input: QualificationInput, other_probability: float
) -> None:
    value = replace(
        qualified_input,
        probability_distributions=({"up": 0.5, "down": other_probability, "neutral": 0.0},),
    )
    assert any("概率" in issue for issue in qualification_issues(value))


@pytest.mark.parametrize("horizon", ["4h", "24h", "72h"])
def test_each_supported_matching_horizon_qualifies(
    qualified_input: QualificationInput, horizon: Horizon
) -> None:
    value = replace(qualified_input, horizon=horizon, forecast_horizon=horizon)
    assert qualification_issues(value) == ()


@pytest.mark.parametrize(
    ("horizon", "forecast_horizon"),
    [("4h", "24h"), ("24h", "72h"), ("1h", "1h"), ("4h", "1h"), ("1h", "4h")],
)
def test_mismatched_or_unsupported_horizon_prevents_qualification(
    qualified_input: QualificationInput, horizon: str, forecast_horizon: str
) -> None:
    value = replace(
        qualified_input,
        horizon=cast(Horizon, horizon),
        forecast_horizon=cast(Horizon, forecast_horizon),
    )
    issues = qualification_issues(value)
    assert len(issues) == 1 and "期限" in issues[0]


@pytest.mark.parametrize(
    ("key_count", "counter_count", "traceable"),
    [(2, 1, True), (3, 0, True), (3, 1, False), (-1, 1, True), (3, -1, True)],
)
def test_insufficient_or_untraceable_evidence_prevents_qualification(
    qualified_input: QualificationInput, key_count: int, counter_count: int, traceable: bool
) -> None:
    value = replace(
        qualified_input,
        key_evidence_count=key_count,
        counter_evidence_count=counter_count,
        sources_traceable=traceable,
    )
    issues = qualification_issues(value)
    assert len(issues) == 1 and "证据" in issues[0]


def test_more_than_minimum_evidence_qualifies(qualified_input: QualificationInput) -> None:
    value = replace(qualified_input, key_evidence_count=4, counter_evidence_count=2)
    assert qualification_issues(value) == ()


@pytest.mark.parametrize(
    ("plan_complete", "review_passed", "report_readable", "reason"),
    [(False, True, True, "方案"), (True, False, True, "审核"), (True, True, False, "报告")],
)
def test_plan_review_or_readability_failure_prevents_qualification(
    qualified_input: QualificationInput,
    plan_complete: bool,
    review_passed: bool,
    report_readable: bool,
    reason: str,
) -> None:
    value = replace(
        qualified_input,
        plan_complete=plan_complete,
        independent_review_passed=review_passed,
        report_persisted_and_readable=report_readable,
    )
    issues = qualification_issues(value)
    assert len(issues) == 1 and reason in issues[0]


def test_all_failed_conditions_are_reported_together(qualified_input: QualificationInput) -> None:
    value = replace(
        qualified_input,
        known_ats=(),
        probability_distributions=(),
        key_evidence_count=0,
        plan_complete=False,
        independent_review_passed=False,
        report_persisted_and_readable=False,
    )
    issues = qualification_issues(value)
    assert len(issues) == 6
    for reason in ("时点", "概率", "证据", "方案", "审核", "报告"):
        assert any(reason in issue for issue in issues)


def test_all_event_p_and_conditional_q_distributions_are_checked(
    qualified_input: QualificationInput,
) -> None:
    value = replace(
        qualified_input,
        research_kind="event",
        event_scenarios=("above", "consensus", "below"),
        probability_distributions=(
            {"above": 0.35, "consensus": 0.50, "below": 0.15},
            {"up": 0.10, "down": 0.70, "neutral": 0.20},
            {"up": 0.30, "down": 0.30, "neutral": 0.40},
            {"up": 0.60, "down": 0.10, "neutral": 0.30},
        ),
    )
    assert qualification_issues(value) == ()
    for index in range(4):
        distributions = list(value.probability_distributions)
        invalid = dict(distributions[index])
        invalid[next(iter(invalid))] += 0.1
        distributions[index] = invalid
        issues = qualification_issues(
            replace(value, probability_distributions=tuple(distributions))
        )
        assert len(issues) == 1 and "概率" in issues[0]


@pytest.mark.parametrize(
    "distributions",
    [
        ({"up": 1.0},),
        ({"up": 0.5, "down": 0.5},),
        ({"up": 0.5, "down": 0.5, "neutral": 0.0, "unknown": 0.0},),
        ({"up": 1.0, "down": 0.0, "neutral": 0.0},) * 2,
    ],
)
def test_ordinary_research_requires_exactly_one_complete_direction_distribution(
    qualified_input: QualificationInput, distributions: tuple[Mapping[str, float], ...]
) -> None:
    issues = qualification_issues(replace(qualified_input, probability_distributions=distributions))
    assert len(issues) == 1 and "概率" in issues[0]


@pytest.mark.parametrize(
    ("scenarios", "distributions"),
    [
        ((), ({"above": 1.0},)),
        (("above", "above"), ({"above": 1.0},) * 3),
        (("",), ({"": 1.0}, {"up": 1.0, "down": 0.0, "neutral": 0.0})),
        ((" ",), ({" ": 1.0}, {"up": 1.0, "down": 0.0, "neutral": 0.0})),
        (("above", "below"), ({"above": 1.0},)),
        (("above",), ({"other": 1.0}, {"up": 1.0, "down": 0.0, "neutral": 0.0})),
        (("above",), ({"above": 1.0}, {"up": 1.0})),
        (("above",), ({"above": 1.0},) * 3),
        (("above", "below"), ({"above": 0.5, "below": 0.5}, {"up": 1.0})),
    ],
)
def test_event_research_rejects_missing_or_ambiguous_scenario_coverage(
    qualified_input: QualificationInput,
    scenarios: tuple[str, ...],
    distributions: tuple[Mapping[str, float], ...],
) -> None:
    value = replace(
        qualified_input,
        research_kind="event",
        event_scenarios=scenarios,
        probability_distributions=distributions,
    )
    issues = qualification_issues(value)
    assert len(issues) == 1 and "概率" in issues[0]
