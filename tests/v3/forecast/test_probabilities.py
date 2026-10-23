"""概率规则使用手算期望：坏分布拒绝，合法六位舍入不丢总质量。"""

import math
from decimal import Decimal

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.probabilities import (
    normalize_probabilities,
    round_probabilities,
    validate_probabilities,
)


@pytest.mark.parametrize(
    "value",
    [
        {"up": 0.5, "down": 0.5},
        {"up": 0.5, "down": 0.5, "neutral": 0, "other": 0},
        {"up": True, "down": 0, "neutral": 0},
        {"up": "0.5", "down": 0.25, "neutral": 0.25},
        {"up": math.nan, "down": 0.5, "neutral": 0.5},
        {"up": math.inf, "down": 0.5, "neutral": 0.5},
        {"up": -0.1, "down": 0.6, "neutral": 0.5},
        {"up": 1.1, "down": 0, "neutral": 0},
        {"up": 0.5, "down": 0.4, "neutral": 0},
        {"up": 1, "down": 0, "neutral": 0.0000011},
    ],
)
def test_invalid_distribution_is_not_silently_normalized(value: dict[str, object]) -> None:
    with pytest.raises(CoreError) as caught:
        round_probabilities(value)
    assert caught.value.code is ErrorCode.PROBABILITY_SUM_INVALID


def test_valid_rounding_uses_deterministic_largest_remainder() -> None:
    values = {"up": 0.3333334, "down": 0.3333333, "neutral": 0.3333333}
    result = round_probabilities(values)
    assert result == {"up": 0.333334, "down": 0.333333, "neutral": 0.333333}
    assert sum(Decimal(str(value)) for value in result.values()) == Decimal(1)
    tied = round_probabilities({"neutral": 1 / 3, "down": 1 / 3, "up": 1 / 3})
    assert tied == result


def test_existing_sum_tolerance_is_inclusive_without_changing_values_before_round() -> None:
    values = {"up": 1, "down": 0, "neutral": 0.000001}
    assert validate_probabilities(values) == {"up": 1.0, "down": 0.0, "neutral": 0.000001}
    assert round_probabilities(values) == {"up": 0.999999, "down": 0.0, "neutral": 0.000001}


def test_median_weights_require_explicit_normalization_and_nonzero_mass() -> None:
    weights = {"up": 0.1, "down": 0.1, "neutral": 0.1}
    assert normalize_probabilities(weights) == {
        "up": 0.333334,
        "down": 0.333333,
        "neutral": 0.333333,
    }
    with pytest.raises(CoreError) as caught:
        normalize_probabilities({"up": 0, "down": 0, "neutral": 0})
    assert caught.value.code is ErrorCode.PROBABILITY_SUM_INVALID
    assert caught.value.context["reason"] == "zero_median_mass"


def test_probability_math_does_not_depend_on_callers_decimal_context() -> None:
    from decimal import localcontext

    with localcontext() as decimal_context:
        decimal_context.prec = 2
        result = round_probabilities({"up": 0.3333334, "down": 0.3333333, "neutral": 0.3333333})
    assert result == {"up": 0.333334, "down": 0.333333, "neutral": 0.333333}
