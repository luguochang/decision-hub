"""固定Decimal精度的理论价和退出情景，不估计价格首次触达概率。"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, DecimalException, localcontext

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate_models import DECIMAL_CONTEXT, utc


def invalid(reason: str) -> CoreError:
    return CoreError(ErrorCode.STAGE_TRANSITION_INVALID, "理论方案计算输入不合规。", reason=reason)


def number(value: str) -> Decimal:
    try:
        result = Decimal(value)
    except (DecimalException, TypeError, ValueError) as error:
        raise invalid("plan_decimal_invalid") from error
    if not result.is_finite():
        raise invalid("plan_decimal_nonfinite")
    return result


def _sign(side: str) -> Decimal:
    if side not in ("long", "short"):
        raise invalid("plan_side_invalid")
    return Decimal(1) if side == "long" else Decimal(-1)


@dataclass(frozen=True)
class Geometry:
    stop: Decimal
    target: Decimal
    valid: bool


def geometry(entry: Decimal, stop_ratio: Decimal, target_ratio: Decimal, side: str) -> Geometry:
    with localcontext(DECIMAL_CONTEXT):
        if any(not value.is_finite() for value in (entry, stop_ratio, target_ratio)) or entry <= 0:
            raise invalid("plan_geometry_input_invalid")
        sign = _sign(side)
        stop, target = entry * (1 - sign * stop_ratio), entry * (1 + sign * target_ratio)
        valid = (
            stop > 0
            and target > 0
            and (stop < entry < target if side == "long" else target < entry < stop)
        )
        return Geometry(stop, target, valid)


@dataclass(frozen=True)
class ScenarioValues:
    gross: Decimal
    fee: Decimal
    funding: Decimal
    net: Decimal


def scenario_values(
    entry: Decimal,
    exit_price: Decimal,
    side: str,
    entry_fee: Decimal,
    exit_fee: Decimal,
    rate: Decimal,
    count: int,
) -> ScenarioValues:
    with localcontext(DECIMAL_CONTEXT):
        if any(
            not value.is_finite() for value in (entry, exit_price, entry_fee, exit_fee, rate)
        ) or (
            entry <= 0
            or exit_price <= 0
            or entry_fee < 0
            or exit_fee < 0
            or type(count) is not int
            or count < 0
        ):
            raise invalid("plan_scenario_input_invalid")
        sign = _sign(side)
        ratio = exit_price / entry
        gross = sign * (ratio - 1)
        fee = entry_fee + exit_fee * ratio
        funding = sign * rate * count
        return ScenarioValues(gross, fee, funding, gross - fee - funding)


@dataclass(frozen=True)
class SettlementSchedule:
    interval_microseconds: int
    count: int
    first: datetime | None
    last: datetime | None
    quoted_count: int
    projected_count: int


def settlement_schedule(
    as_of: datetime, target_end: datetime, funding_time: datetime, next_funding_time: datetime
) -> SettlementSchedule:
    start, end, anchor, following = map(utc, (as_of, target_end, funding_time, next_funding_time))
    interval = following - anchor
    if end <= start or interval.total_seconds() <= 0:
        raise invalid("plan_funding_interval_invalid")
    offset = (start - anchor) // interval + 1 if anchor <= start else 0
    first = anchor + interval * offset
    count = (end - first) // interval + 1 if first <= end else 0
    quoted = sum(start < moment <= end for moment in (anchor, following))
    micros = interval.days * 86_400_000_000 + interval.seconds * 1_000_000 + interval.microseconds
    return SettlementSchedule(
        micros,
        count,
        first if count else None,
        first + interval * (count - 1) if count else None,
        quoted,
        count - quoted,
    )
