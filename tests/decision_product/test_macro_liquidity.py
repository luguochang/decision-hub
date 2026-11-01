from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from packages.kernel.decision_hub_kernel.application.macro_liquidity import (
    MacroObservation,
    macro_liquidity_dashboard,
)


def obs(day: str, value: str | None, release: datetime | None = None) -> MacroObservation:
    period = date.fromisoformat(day)
    return MacroObservation(period, release or datetime.combine(period, datetime.min.time(), UTC),
                            None if value is None else Decimal(value))


def metric(payload: dict[str, Any], name: str) -> dict[str, Any]:
    return next(row for row in payload["metrics"] if row["id"] == name)


def history() -> dict[str, list[MacroObservation]]:
    return {series: [obs("2026-10-21", prior), obs("2026-10-28", latest,
                    datetime(2026, 10, 29, 20, 30, tzinfo=UTC))]
            for series, prior, latest in [("WALCL", "6800000", "6750000"),
                                         ("WTREGEN", "950000", "1000000"),
                                         ("RRPONTSYD", "1", "0.2"),
                                         ("WRESBAL", "2950000", "2894000")]}


def test_units_weekly_change_and_no_lookahead() -> None:
    data = history()
    before = macro_liquidity_dashboard(data, datetime(2026, 10, 29, 20, 29, tzinfo=UTC))
    after = macro_liquidity_dashboard(data, datetime(2026, 10, 29, 20, 31, tzinfo=UTC))
    assert Decimal(metric(before, "net_liquidity")["value"]) == Decimal("5849")
    latest = metric(after, "net_liquidity")
    assert Decimal(latest["value"]) == Decimal("5749.8")
    assert Decimal(latest["weekly_change"]) == Decimal("-99.2")
    assert latest["available_at"] == "2026-10-29T20:30:00+00:00"
    assert Decimal(metric(after, "reserve_distance")["value"]) == 94
    assert metric(after, "tga")["unit"] == "十亿美元"


def test_four_week_change_percentile_uses_only_past_year_and_missing_unknown() -> None:
    data = history()
    for series, value in [("WALCL", "7000000"), ("WTREGEN", "900000"),
                          ("RRPONTSYD", "1")]:
        data[series].insert(0, obs("2026-09-30", value))
    data["VIXCLS"] = [obs("2024-01-01", "99"), obs("2026-10-20", "10"),
                      obs("2026-10-28", "20"), obs("2026-11-02", "1")]
    payload = macro_liquidity_dashboard(data, datetime(2026, 10, 30, tzinfo=UTC))
    assert Decimal(metric(payload, "net_liquidity")["four_week_change"]) == Decimal("-349.2")
    assert Decimal(metric(payload, "vix")["percentile_1y"]) == 1
    assert metric(payload, "sofr_iorb")["value"] is None
    data["WTREGEN"][-1] = obs("2026-10-28", None)
    assert metric(macro_liquidity_dashboard(data, datetime(2026, 10, 30, tzinfo=UTC)),
                  "net_liquidity")["value"] is None


def test_rate_spread_matches_dates_and_future_periods_excluded() -> None:
    cutoff = datetime(2026, 10, 30, tzinfo=UTC)
    data = {"SOFR": [obs("2026-10-28", "3.71")],
            "IORB": [obs("2026-10-28", "3.65"), obs("2026-11-02", "3.65", cutoff)]}
    assert Decimal(metric(macro_liquidity_dashboard(data, cutoff), "sofr_iorb")["value"]) == 6
    data["IORB"] = [obs("2026-10-27", "3.65")]
    assert metric(macro_liquidity_dashboard(data, cutoff), "sofr_iorb")["value"] is None


def test_naive_query_clock_rejected() -> None:
    with pytest.raises(ValueError, match="timezone"):
        macro_liquidity_dashboard({}, datetime(2026, 10, 30))
