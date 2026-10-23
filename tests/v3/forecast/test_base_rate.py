"""合成小时序列验证基率标签、缺口、非重叠采样与确定性十进制计算。"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate import (
    calculate_base_rate,
    classify_return,
    empirical_quantile,
)
from packages.core_v3.forecast.base_rate_models import BaseRateConfig, BaseRateInputs, HourlyCandle

AS_OF = datetime(2026, 1, 1, 0, 5, tzinfo=UTC)


def candles(count: int = 500) -> tuple[HourlyCandle, ...]:
    end = AS_OF.replace(minute=0)
    result: list[HourlyCandle] = []
    for index in range(count):
        opened = end - timedelta(hours=count - index)
        raw = (
            str(int(opened.timestamp() * 1000)),
            "100",
            "100",
            "100",
            "100",
            "1",
            "1",
            "100",
            "1",
        )
        result.append(
            HourlyCandle(
                open_at=opened,
                known_at=AS_OF - timedelta(seconds=1),
                source_id=f"synthetic:hour:{index}",
                open="100",
                high="100",
                low="100",
                close="100",
                volume="1",
                volume_ccy="1",
                volume_quote="100",
                raw=raw,
            )
        )
    return tuple(result)


def inputs(bars: tuple[HourlyCandle, ...] | None = None) -> BaseRateInputs:
    return BaseRateInputs(
        run_id="synthetic-run",
        symbol="BTC-USDT-PERP",
        horizon="4h",
        as_of=AS_OF,
        config=BaseRateConfig(),
        candles=candles() if bars is None else bars,
    )


@pytest.mark.parametrize(
    "value,label",
    [
        ("0.005", "neutral"),
        ("-0.005", "neutral"),
        ("0.005000001", "up"),
        ("-0.005000001", "down"),
        ("0", "neutral"),
    ],
)
def test_deadband_boundaries_are_explicit_engineering_labels(value: str, label: str) -> None:
    assert classify_return(Decimal(value)) == label


def test_r7_quantiles_and_flat_market_counts_are_exact_and_un_calibrated() -> None:
    assert empirical_quantile([Decimal(0), Decimal(10)], Decimal("0.33")) == Decimal("3.30")
    result = calculate_base_rate(inputs())
    assert result.matched_count >= 60
    assert result.counts == {"up": 0, "down": 0, "neutral": result.matched_count}
    assert result.probabilities == {"up": 0.0, "down": 0.0, "neutral": 1.0}
    assert result.current_regime == "low"
    assert result.return_abs_quantiles == {"q50": "0", "q90": "0", "q95": "0"}
    assert result.calibrated is False and result.historical_point_in_time is False
    assert result.target_end == AS_OF + timedelta(hours=4)
    assert result.reference_at == AS_OF.replace(minute=0)
    assert result.manifest_sha256 == inputs().manifest_sha256
    assert all(
        sample.anchor.hour % 4 == 0 and sample.end == sample.anchor + timedelta(hours=4)
        for sample in result.samples
    )
    assert all(
        first.end <= second.anchor
        for first, second in zip(result.samples, result.samples[1:], strict=False)
    )
    assert result.candidate_count == result.eligible_count + sum(result.excluded_counts.values())


def test_current_history_gap_cannot_be_hidden_by_using_an_older_reference() -> None:
    bars = candles()
    with pytest.raises(CoreError) as caught:
        calculate_base_rate(inputs(bars[:-2] + bars[-1:]))
    assert caught.value.code is ErrorCode.BASE_RATE_INSUFFICIENT


def test_missing_latest_completed_hours_cannot_use_a_stale_reference() -> None:
    with pytest.raises(CoreError) as caught:
        calculate_base_rate(inputs(candles()[:-2]))
    assert caught.value.code is ErrorCode.BASE_RATE_INSUFFICIENT
    assert caught.value.context["reason"] == "current_reference_missing"


def test_missing_historical_hour_is_excluded_without_interpolation() -> None:
    bars = candles()
    before = calculate_base_rate(inputs(bars))
    after = calculate_base_rate(inputs(bars[:200] + bars[201:]))
    assert after.eligible_count < before.eligible_count
    assert after.matched_count < before.matched_count
    assert after.excluded_counts["missing_history"] > before.excluded_counts["missing_history"]


def test_sixty_matching_samples_is_a_real_minimum() -> None:
    with pytest.raises(CoreError) as caught:
        calculate_base_rate(inputs(candles(100)))
    assert caught.value.code is ErrorCode.BASE_RATE_INSUFFICIENT
    assert caught.value.context["minimum_matches"] == 60


def test_decimal_global_context_and_input_order_cannot_change_result() -> None:
    frozen = inputs()
    expected = calculate_base_rate(frozen)
    with localcontext() as context:
        context.prec = 5
        actual = calculate_base_rate(frozen)
    assert actual == expected
    reordered = inputs(tuple(reversed(candles())))
    assert calculate_base_rate(reordered) == expected


def mixed_candles(count: int = 1000) -> tuple[HourlyCandle, ...]:
    result: list[HourlyCandle] = []
    for candle in candles(count):
        block = int(candle.close_at.timestamp()) // (4 * 3600)
        close = ("100", "101", "100")[block % 3]
        previous_block = int(candle.open_at.timestamp()) // (4 * 3600)
        opened = ("100", "101", "100")[previous_block % 3]
        high, low = ("101", "100") if opened != close else (close, close)
        data = candle.model_dump()
        data.update(open=opened, high=high, low=low, close=close)
        data["raw"] = (candle.raw[0], opened, high, low, close, *candle.raw[5:])
        result.append(HourlyCandle.model_validate(data))
    return tuple(result)


def test_nonflat_prices_produce_three_labels_and_deterministic_six_decimal_probabilities() -> None:
    frozen = inputs(mixed_candles())
    expected = calculate_base_rate(frozen)
    assert all(expected.counts[key] > 0 for key in ("up", "down", "neutral"))
    assert sum(Decimal(str(value)) for value in expected.probabilities.values()) == Decimal(1)
    assert all(round(value, 6) == value for value in expected.probabilities.values())
    assert expected.return_abs_quantiles["q90"] == "0.01"
    assert expected.return_abs_quantiles["q95"] == "0.01"
    assert all(
        sample.known_at < AS_OF and len(sample.source_ids) == 29 for sample in expected.samples
    )
    with localcontext() as context:
        context.prec = 3
        actual = calculate_base_rate(frozen)
    assert actual == expected
    assert calculate_base_rate(inputs(tuple(reversed(mixed_candles())))) == expected
