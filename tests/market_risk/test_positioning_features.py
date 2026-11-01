from __future__ import annotations

import importlib
import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

NOW = datetime(2026, 10, 20, tzinfo=UTC)


def api() -> Any:
    try:
        return importlib.import_module(
            "packages.kernel.decision_hub_kernel.application.positioning_features")
    except ModuleNotFoundError:
        pytest.fail("T3 positioning feature implementation is missing")


def history(*, crowded: bool = False) -> list[Any]:
    module = api()
    rows: list[Any] = []
    for hour in range(93 * 24 + 1):
        end = NOW - timedelta(hours=93 * 24 - hour)
        phase = hour % 41
        values = dict(oi_value=10000 + hour, close=100 + math.sin(hour / 10),
                      global_ls_ratio=1 + phase / 100, top_ls_ratio=1 + phase / 200,
                      taker_ratio=1 + phase / 200, basis=phase / 10000,
                      dvol=40 + phase / 10)
        if crowded and end == NOW:
            values.update(oi_value=20000, close=90, global_ls_ratio=10)
        rows.extend(module.PositioningRow(end, key, Decimal(str(value)), 3600)
                    for key, value in values.items())
        if hour % 8 == 0:
            rate = Decimal("0.01") if crowded and end == NOW else Decimal(phase - 20) / 100000
            rows.append(module.PositioningRow(end, "funding_rate", rate, 28800))
    return rows


def test_future_extremes_and_unavailable_rows_cannot_leak() -> None:
    module = api()
    rows = history(crowded=True)
    expected = module.compute_features(rows, as_of=NOW)
    future = [replace(row, period_end=NOW + timedelta(hours=1), value=Decimal("1e50"))
              for row in rows[-8:]]
    future.append(module.PositioningRow(NOW, "macro_VIXCLS", Decimal(999), 86400,
                                       available_at=NOW + timedelta(days=1)))
    assert module.compute_features([*rows, *future], as_of=NOW) == expected
    assert expected.long_crowding is not None
    assert "macro_VIXCLS" not in expected.values


def test_mirror_swaps_crowding_and_a_b_with_ties() -> None:
    module = api()
    rows = history(crowded=True)
    mirrored = []
    for row in rows:
        value = row.value
        if value is not None and row.metric in {
                "close", "global_ls_ratio", "top_ls_ratio", "taker_ratio"}:
            value = Decimal(1) / value
        elif value is not None and row.metric in {"funding_rate", "basis"}:
            value = -value
        mirrored.append(replace(row, value=value))
    original = module.compute_features(rows, as_of=NOW)
    inverse = module.compute_features(mirrored, as_of=NOW)
    assert original.state == "A"
    assert inverse.state == "B"
    assert original.long_crowding == pytest.approx(inverse.short_crowding, abs=1e-12)
    assert original.short_crowding == pytest.approx(inverse.long_crowding, abs=1e-12)
    assert original.values["f3"] == pytest.approx(-inverse.values["f3"])
    assert original.values["f7"] == pytest.approx(-inverse.values["f7"])
    assert original.values["f6"] == pytest.approx(-inverse.values["f6"])


def test_ten_rows_hand_calculated_cold_window_and_midrank() -> None:
    module = api()
    rows = [module.PositioningRow(NOW - timedelta(hours=9 - i), "global_ls_ratio",
                                  Decimal(i + 1), 3600) for i in range(10)]
    result = module.compute_features(rows, as_of=NOW)
    assert result.values["f4"] is None
    assert result.sample_count["f4"] == 9
    assert result.state == "unknown"
    assert "f4" in result.missing
    names = ("f1_4h", "f1_24h", "f3", "f4", "f5", "f8", "f8_deviation", "f9", "f9_level",
             "f9_change_24h", "f10", "rv_percentile", "oi_percentile", "f1_24h_percentile",
             "f3_percentile", "funding", "funding_previous_24h", "f2", "f6", "f7")
    assert result.values == dict.fromkeys(names)
    assert result.sample_count == {name: 9 if name == "f4" else 0 for name in names}
    assert result.missing == names
    assert result.long_crowding is None and result.short_crowding is None
    series = module._Series(3600)
    for row in rows:
        series.add(row.period_end, float(row.value))
    series.prepare(NOW)
    # References are 1..9: midrank(5)=(4+5)/18=1/2, mean=5, variance=20/3.
    assert series.percentile(5) == 0.5
    assert series.mean == 5
    assert series.std == pytest.approx(math.sqrt(20 / 3))
    assert series.percentile(10) == 1


@pytest.mark.parametrize("missing", ["gap", "null"])
def test_missing_hour_in_window_is_unknown_without_interpolation(missing: str) -> None:
    module = api()
    rows = history()
    gap = NOW - timedelta(hours=2)
    damaged = [replace(row, value=None) if missing == "null" and row.period_end == gap
               and row.metric == "global_ls_ratio" else row for row in rows
               if not (missing == "gap" and row.period_end == gap
                       and row.metric == "global_ls_ratio")]
    result = module.compute_features(damaged, as_of=NOW)
    assert result.values["f4"] is None
    assert result.long_crowding is None
    assert result.state == "unknown"


def test_kline_gap_invalidates_returns_and_realized_volatility() -> None:
    module = api()
    rows = [row for row in history() if not (
        row.metric == "close" and row.period_end == NOW - timedelta(hours=2))]
    result = module.compute_features(rows, as_of=NOW)
    assert result.values["f2"] is None
    assert result.values["f10"] is None
    assert result.state == "unknown"


def test_funding_sign_transition_and_oi_drop_select_c_without_liquidations() -> None:
    module = api()
    rows = history()
    rows = [replace(row, value=Decimal("-0.001")) if row.metric == "funding_rate"
            and row.period_end == NOW else replace(row, value=Decimal("0.001"))
            if row.metric == "funding_rate" else replace(row, value=Decimal("9000"))
            if row.metric == "oi_value" and row.period_end == NOW else row for row in rows]
    result = module.compute_features(rows, as_of=NOW)
    assert result.state == "C"
    assert result.values["f1_24h"] < -0.08
    assert not any("liq" in name for name in result.values)


def test_incremental_output_equals_pure_queries() -> None:
    module = api()
    rows = history(crowded=True)
    points = [NOW - timedelta(hours=4), NOW]
    actual = list(module.iter_features(sorted(rows, key=lambda row: row.visible_at), points))
    assert actual == [module.compute_features(rows, as_of=t) for t in points]


def test_snapshot_conversion_ignores_okx_and_liquidation_and_keeps_fetch_time() -> None:
    from packages.kernel.decision_hub_kernel.ports.positioning import PositioningSnapshotV1

    module = api()
    snapshot = PositioningSnapshotV1(
        symbol="BTCUSDT", venue="binance", metric="funding_rate", status="ok",
        value=Decimal("0.0001"), unit="rate", period_end=NOW, fetched_at=NOW,
        source_url="https://example.test", raw_sha256="a" * 64)
    row = module.row_from_snapshot(snapshot)
    assert row.metric == "funding_rate" and row.value == Decimal("0.0001")
    assert row.available_at == NOW
    assert module.row_from_snapshot(snapshot.model_copy(update={"venue": "okx"})) is None
    assert module.row_from_snapshot(snapshot.model_copy(update={"metric": "liq_long_1h"})) is None


def test_history_conversion_preserves_funding_milliseconds_and_empty_metrics() -> None:
    module = api()
    rows = module.rows_from_history({"period_end": "2026-10-20T00:00:00.002000+00:00",
                                     "last_funding_rate": "0.001"}, "funding")
    assert rows[0].period_end == NOW + timedelta(milliseconds=2)
    assert module.compute_features(rows, as_of=NOW).sample_count["f3"] == 0
    metrics = module.rows_from_history({"period_end": NOW.isoformat(),
                                       "count_long_short_ratio": ""}, "metrics")
    assert next(row.value for row in metrics if row.metric == "global_ls_ratio") is None


def test_naive_time_rejected() -> None:
    with pytest.raises(ValueError):
        api().compute_features([], as_of=NOW.replace(tzinfo=None))


def test_missing_quadrant_does_not_silently_omit_crowding_bonus() -> None:
    module = api()
    rows = [row for row in history(crowded=True) if row.metric != "close"]
    result = module.compute_features(rows, as_of=NOW)
    assert result.long_crowding is None
    assert result.short_crowding is None
    assert result.state == "unknown"


def test_zero_taker_observation_is_included_in_arithmetic_mean() -> None:
    module = api()
    rows = [row for row in history() if row.metric != "taker_ratio"]
    for i in range(93 * 24 * 2 + 1):
        rows.append(module.PositioningRow(NOW - timedelta(minutes=30 * (93 * 48 - i)),
                                          "taker_ratio", Decimal(1), 1800))
    rows = [replace(row, value=Decimal(0)) if row.metric == "taker_ratio" and (
        row.period_end == NOW - timedelta(minutes=30)) else row for row in rows]
    result = module.compute_features(rows, as_of=NOW)
    assert result.values["f7"] == pytest.approx(-0.6931471805599453)
    assert result.sample_count["f7"] == 2


def test_d_state_requires_low_implied_and_realized_volatility() -> None:
    module = api()
    rows = history()
    changed = []
    for row in rows:
        value = row.value
        if row.metric == "close" and row.period_end >= NOW - timedelta(hours=24):
            value = Decimal(100)
        elif row.period_end == NOW:
            value = {"dvol": Decimal(10), "oi_value": Decimal(20000),
                     "funding_rate": Decimal(0)}.get(row.metric, value)
        changed.append(replace(row, value=value))
    result = module.compute_features(changed, as_of=NOW)
    assert result.state == "D"
    assert result.values["f10"] == 0
    assert result.values["f9"] == 0


def test_reference_window_expires_old_extreme_without_rebuilding_queries() -> None:
    module = api()
    series = module._Series(86400)
    for day in range(100):
        series.add(NOW - timedelta(days=99 - day), 1000.0 if day == 0 else float(day))
    series.prepare(NOW - timedelta(days=9))
    assert series.percentile(999) == pytest.approx(89 / 90)
    series.prepare(NOW)
    assert series.percentile(999) == 1
    assert series.mean == 53.5


def test_constant_funding_reference_does_not_manufacture_extreme_z_score() -> None:
    module = api()
    rows = [module.PositioningRow(NOW - timedelta(hours=8 * (270 - i)), "funding_rate",
                                  Decimal("0.0001") if i < 270 else Decimal("0.0002"),
                                  28800) for i in range(271)]
    result = module.compute_features(rows, as_of=NOW)
    assert result.values["f3"] is None
    assert result.sample_count["f3"] == 270


def test_realtime_funding_polls_do_not_reweight_settlement_reference() -> None:
    from packages.kernel.decision_hub_kernel.ports.positioning import PositioningSnapshotV1

    module = api()
    rows = [row for row in history() if row.period_end < NOW - timedelta(hours=1)]
    samples = []
    for minutes in (30, 15, 0):
        t = NOW - timedelta(minutes=minutes)
        snapshot = PositioningSnapshotV1(
            symbol="BTCUSDT", venue="binance", metric="funding_rate", status="ok",
            value=Decimal("0.0003"), unit="rate", period_end=t, fetched_at=t,
            source_url="https://example.test", raw_sha256="b" * 64)
        samples.append(module.row_from_snapshot(snapshot))
    expected = module.compute_features([*rows, samples[-1]], as_of=NOW)
    actual = module.compute_features([*rows, *samples], as_of=NOW)
    assert actual.sample_count["f3"] == expected.sample_count["f3"] == 270
    assert actual.values["f3"] == expected.values["f3"]
    assert actual.values["funding"] == 0.0003


def test_aware_offsets_are_normalized_to_utc() -> None:
    from datetime import timezone

    module = api()
    local = NOW.astimezone(timezone(timedelta(hours=8)))
    row = module.PositioningRow(local, "oi_value", Decimal(1))
    result = module.compute_features([row], as_of=local)
    assert row.period_end.tzinfo == UTC
    assert result.as_of.tzinfo == UTC


def test_macro_available_at_is_respected_without_affecting_crowding() -> None:
    module = api()
    rows = history(crowded=True)
    expected = module.compute_features(rows, as_of=NOW)
    macro = [module.PositioningRow(NOW - timedelta(days=1), "macro_VIXCLS", Decimal(20),
                                   86400, available_at=NOW),
             module.PositioningRow(NOW, "macro_VIXCLS", Decimal(1000), 86400,
                                   available_at=NOW + timedelta(hours=1))]
    actual = module.compute_features([*rows, *macro], as_of=NOW)
    assert actual.values["macro_VIXCLS"] == 20
    assert actual.long_crowding == expected.long_crowding
    assert actual.short_crowding == expected.short_crowding
    assert actual.state == expected.state


def test_current_metrics_bucket_missing_is_not_carried_forward() -> None:
    module = api()
    rows = [module.PositioningRow(NOW - timedelta(minutes=5 * (25920 - i)),
                                  "global_ls_ratio", Decimal("1.2")) for i in range(25920)]
    result = module.compute_features(rows, as_of=NOW)
    assert result.values["f4"] is None


@pytest.mark.parametrize("prior,current", [("10000", "9200"), ("10001", "9200.92"),
                                           ("100.01", "92.0092")])
def test_exact_eight_percent_drop_is_inclusive_for_state_c(prior: str, current: str) -> None:
    module = api()
    rows = [module.PositioningRow(NOW - timedelta(hours=2208 - i), "oi_value",
                                  Decimal(prior) if i < 2208 else Decimal(current), 3600)
            for i in range(2209)]
    rows.extend(module.PositioningRow(NOW - timedelta(hours=8 * (276 - i)), "funding_rate",
                                      Decimal("0.0001") if i < 276 else Decimal("-0.0001"), 28800)
                for i in range(277))
    result = module.compute_features(rows, as_of=NOW)
    assert result.values["f1_24h"] == -0.08
    assert result.state == "C"


def test_expired_query_only_snapshot_cannot_replace_missing_current_dvol() -> None:
    module = api()
    rows = [row for row in history() if not (row.metric == "dvol" and row.period_end == NOW)]
    rows.append(module.PositioningRow(NOW - timedelta(hours=1), "dvol", Decimal(999), 3600,
                                      available_at=NOW - timedelta(hours=1), reference=False))
    result = module.compute_features(rows, as_of=NOW)
    assert result.values["f9"] is None


def test_missing_last_reference_bucket_is_not_replaced_by_fresh_query() -> None:
    module = api()
    rows = [module.PositioningRow(NOW - timedelta(hours=2160 - i), "dvol", Decimal(30), 3600)
            for i in range(2159)]
    rows.append(module.PositioningRow(NOW, "dvol", Decimal(40), 3600,
                                      available_at=NOW, reference=False))
    result = module.compute_features(rows, as_of=NOW)
    assert result.values["f9"] is None
