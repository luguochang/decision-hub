"""每1USDT入场名义的纯情景计算，数值为明确合成手算样本。"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext

import pytest

from packages.core_v3.forecast.plan_math import geometry, scenario_values, settlement_schedule

D = Decimal
AS_OF = datetime(2026, 1, 1, tzinfo=UTC)


def test_long_short_geometry_uses_original_quantile_distances_without_floor() -> None:
    long = geometry(D("100"), D("0.02"), D("0.05"), "long")
    short = geometry(D("100"), D("0.02"), D("0.05"), "short")
    assert (long.stop, long.target, long.valid) == (D("98"), D("105"), True)
    assert (short.stop, short.target, short.valid) == (D("102"), D("95"), True)
    zero = geometry(D("100"), D(0), D(0), "long")
    assert zero.stop == zero.target == D("100") and not zero.valid
    assert not geometry(D("100"), D("0.02"), D("1.1"), "short").valid


@pytest.mark.parametrize(
    "side,exit_price,want",
    [
        ("long", "105", ("0.05", "0.001025", "0.001", "0.047975")),
        ("long", "98", ("-0.02", "0.00099", "0.001", "-0.02199")),
        ("short", "95", ("0.05", "0.000975", "-0.001", "0.050025")),
        ("short", "102", ("-0.02", "0.00101", "-0.001", "-0.02001")),
    ],
)
def test_exit_notional_fee_and_signed_funding_are_hand_checked(
    side: str,
    exit_price: str,
    want: tuple[str, str, str, str],
) -> None:
    values = scenario_values(D("100"), D(exit_price), side, D("0.0005"), D("0.0005"), D("0.001"), 1)
    assert (values.gross, values.fee, values.funding, values.net) == tuple(
        D(value) for value in want
    )


def test_negative_funding_and_zero_known_settlement_are_distinct_from_unknown() -> None:
    long = scenario_values(D(100), D(105), "long", D("0.0005"), D("0.0005"), D("-0.001"), 1)
    short = scenario_values(D(100), D(95), "short", D("0.0005"), D("0.0005"), D("-0.001"), 1)
    assert long.funding == D("-0.001") and long.net == D("0.049975")
    assert short.funding == D("0.001") and short.net == D("0.048025")
    schedule = settlement_schedule(
        AS_OF, AS_OF + timedelta(hours=4), AS_OF + timedelta(hours=5), AS_OF + timedelta(hours=13)
    )
    assert schedule.count == 0 and schedule.first is None and schedule.last is None


def test_real_period_and_boundary_include_end_but_exclude_asof() -> None:
    schedule = settlement_schedule(
        AS_OF, AS_OF + timedelta(hours=4), AS_OF, AS_OF + timedelta(hours=2)
    )
    assert schedule.count == 2 and schedule.first == AS_OF + timedelta(hours=2)
    assert schedule.last == AS_OF + timedelta(hours=4)
    assert schedule.quoted_count == 1 and schedule.projected_count == 1
    one_hour = settlement_schedule(
        AS_OF, AS_OF + timedelta(hours=4), AS_OF + timedelta(hours=1), AS_OF + timedelta(hours=2)
    )
    assert one_hour.count == 4 and one_hour.quoted_count == 2 and one_hour.projected_count == 2
    assert one_hour.interval_microseconds == 3_600_000_000


def test_stale_cycle_extension_is_explicit_and_count_avoids_enumerating_timestamps() -> None:
    result = settlement_schedule(
        AS_OF, AS_OF + timedelta(hours=4), AS_OF - timedelta(hours=3), AS_OF - timedelta(hours=2)
    )
    assert result.count == 4 and result.projected_count == 4 and result.quoted_count == 0
    tiny = settlement_schedule(
        AS_OF,
        AS_OF + timedelta(hours=4),
        AS_OF + timedelta(milliseconds=1),
        AS_OF + timedelta(milliseconds=2),
    )
    assert tiny.count == 14_400_000 and tiny.projected_count == 14_399_998


def test_math_is_independent_of_ambient_decimal_precision() -> None:
    with localcontext() as context:
        context.prec = 2
        result = scenario_values(D(100), D(105), "long", D("0.0005"), D("0.0005"), D("0.001"), 1)
    assert result.net == D("0.047975")
