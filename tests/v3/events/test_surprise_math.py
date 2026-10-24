"""明确合成数值，防止缺共识、单位换算或混合向量被假称中性。"""

from datetime import UTC, datetime
from decimal import getcontext

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.release_models import MetricIdentity
from packages.core_v3.forecast.event_scenario_models import MetricInput
from packages.core_v3.forecast.event_surprise import compare_metrics

NOW = datetime(2026, 11, 12, 13, 31, tzinfo=UTC)


def identity(**changes: object) -> MetricIdentity:
    return MetricIdentity.model_validate(
        {
            "metric_id": "us.cpi.headline.yoy",
            "family": "CPI",
            "release_id": "synthetic-release",
            "reference_period": "2026-10",
            "seasonal_adjustment": "NSA",
            "statistical_basis": "headline_yoy",
            "phase": "initial",
            "unit": "%",
            "rate_basis": "not_applicable",
            **changes,
        }
    )


def item(actual: str | None, consensus: str | None, **changes: object) -> MetricInput:
    return MetricInput(
        identity=identity(**changes),
        actual_identity=identity(**changes),
        actual=actual,
        consensus=consensus,
        actual_observation_id="a" * 64,
        consensus_observation_id="b" * 64 if consensus is not None else None,
    )


@pytest.mark.parametrize(
    ("actual", "consensus", "delta", "relation"),
    [
        ("3.2", "2.9", "0.3", "above_consensus"),
        ("-1", "0", "-1", "below_consensus"),
        ("0", "0", "0", "in_line_numeric"),
    ],
)
def test_percent_difference_is_percentage_points_without_zero_division(
    actual: str, consensus: str, delta: str, relation: str
) -> None:
    result = compare_metrics((item(actual, consensus),))
    assert result.metrics[0].difference == delta
    assert result.metrics[0].difference_unit == "percentage_points"
    assert result.metrics[0].relation == relation
    assert result.metrics[0].z_score is None and result.metrics[0].median is None


def test_missing_consensus_does_not_become_equal_or_neutral() -> None:
    result = compare_metrics((item("3.2", None),))
    assert result.covered == 0 and result.required == 1 and result.status == "unavailable"
    assert result.metrics[0].difference is None and result.metrics[0].relation is None


def test_mixed_vector_keeps_each_sign_and_unknown_identity_is_not_self_proof() -> None:
    other = item("2.0", "2.1", metric_id="us.cpi.core.yoy", statistical_basis="core_yoy")
    result = compare_metrics((item("3.3", "3.2"), other))
    assert result.status == "complete" and result.vector == "mixed"
    unknown = compare_metrics((item("3.2", "3.2", seasonal_adjustment="unknown"),))
    assert unknown.status == "unavailable" and unknown.metrics[0].reason == "identity_unproven"


def test_k_is_converted_once_and_decimal_context_cannot_change_facts() -> None:
    initial = getcontext().prec
    try:
        getcontext().prec = 2
        result = compare_metrics((item("150.25", "100.10", unit="K"),))
    finally:
        getcontext().prec = initial
    assert result.metrics[0].difference == "50150"
    assert result.metrics[0].difference_unit == "base_quantity"


@pytest.mark.parametrize("value", [True, 3.2, "NaN", "Infinity", "1e999999"])
def test_invalid_numeric_values_cannot_escape_through_shallow_frozen_models(value: object) -> None:
    damaged = item("3.2", "3.1").model_copy(update={"actual": value})
    with pytest.raises(CoreError):
        compare_metrics((damaged,))


def test_fomc_statement_is_qualitative_and_identity_mismatch_is_unavailable() -> None:
    text = item(None, None, family="FOMC", phase="statement", rate_basis="unknown")
    assert compare_metrics((text,)).status == "qualitative_only"
    number = item("3.2", "3.1")
    wrong = number.model_copy(update={"actual_identity": identity(reference_period="2026-09")})
    assert compare_metrics((wrong,)).metrics[0].reason == "identity_mismatch"


@pytest.mark.parametrize("field,value", [("statistical_basis", "UNKNOWN"), ("phase", "unknown ")])
def test_noncanonical_unknown_cannot_count_as_proven_identity(field: str, value: str) -> None:
    base = item("3.2", "3.1")
    damaged_identity = base.identity.model_copy(update={field: value})
    damaged = base.model_copy(
        update={"identity": damaged_identity, "actual_identity": damaged_identity}
    )
    with pytest.raises(CoreError):
        compare_metrics((damaged,))


def test_fomc_numeric_decision_requires_a_proven_rate_endpoint() -> None:
    values = item(
        "4.5",
        "4.25",
        family="FOMC",
        phase="decision",
        statistical_basis="target_rate",
        rate_basis="not_applicable",
    )
    result = compare_metrics((values,))
    assert result.status == "unavailable" and result.metrics[0].reason == "identity_unproven"
