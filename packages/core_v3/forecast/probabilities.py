"""先拒绝非法分布，再以固定十进制精度确定性分配六位舍入余量。"""

from collections.abc import Mapping
from decimal import ROUND_FLOOR, Decimal, localcontext

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate_models import DECIMAL_CONTEXT, Direction

DIRECTIONS: tuple[Direction, ...] = ("up", "down", "neutral")
_SCALE = Decimal(1_000_000)
_SUM_TOLERANCE = Decimal("0.000001")


def invalid_probability(reason: str) -> CoreError:
    return CoreError(
        ErrorCode.PROBABILITY_SUM_INVALID, "方向概率不符合完整合法分布。", reason=reason
    )


def _numbers[K: str](values: Mapping[K, object]) -> dict[Direction, Decimal]:
    if set(values) != set(DIRECTIONS):
        raise invalid_probability("probability_directions_invalid")
    source: dict[str, object] = {key: value for key, value in values.items()}
    result: dict[Direction, Decimal] = {}
    for direction in DIRECTIONS:
        value = source[direction]
        if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
            raise invalid_probability("probability_value_invalid")
        number = Decimal(str(value))
        if not number.is_finite() or not Decimal(0) <= number <= Decimal(1):
            raise invalid_probability("probability_value_invalid")
        result[direction] = number
    return result


def validate_probabilities[K: str](values: Mapping[K, object]) -> dict[Direction, float]:
    with localcontext(DECIMAL_CONTEXT):
        numbers = _numbers(values)
        if abs(sum(numbers.values()) - Decimal(1)) > _SUM_TOLERANCE:
            raise invalid_probability("probability_sum_invalid")
        return {key: float(numbers[key]) for key in DIRECTIONS}


def _round(numbers: Mapping[Direction, Decimal]) -> dict[Direction, float]:
    total = sum(numbers.values())
    if total == 0:
        raise invalid_probability("zero_median_mass")
    exact = {key: numbers[key] * _SCALE / total for key in DIRECTIONS}
    units = {key: int(exact[key].to_integral_value(rounding=ROUND_FLOOR)) for key in DIRECTIONS}
    order = sorted(DIRECTIONS, key=lambda key: (-(exact[key] - units[key]), DIRECTIONS.index(key)))
    for key in order[: 1_000_000 - sum(units.values())]:
        units[key] += 1
    return {key: float(Decimal(units[key]) / _SCALE) for key in DIRECTIONS}


def round_probabilities[K: str](values: Mapping[K, object]) -> dict[Direction, float]:
    with localcontext(DECIMAL_CONTEXT):
        validate_probabilities(values)
        return _round(_numbers(values))


def normalize_probabilities[K: str](weights: Mapping[K, object]) -> dict[Direction, float]:
    """仅供合法中位数权重归一化；模型原始分布必须先用 round_probabilities 校验。"""
    with localcontext(DECIMAL_CONTEXT):
        return _round(_numbers(weights))
