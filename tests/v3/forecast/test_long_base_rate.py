"""长周期使用独立非重叠目标，配置版本不能冒充旧四小时。"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate import calculate_base_rate
from packages.core_v3.forecast.base_rate_models import (
    BaseRateInputs,
    BaseRateResult,
    HourlyCandle,
    base_rate_config,
    base_rate_target_definition,
)
from packages.core_v3.horizons import Horizon, horizon_hours

from .test_base_rate import AS_OF, candles


def long_inputs(horizon: Horizon, count: int | None = None) -> BaseRateInputs:
    config = base_rate_config(horizon)
    return BaseRateInputs(
        schema_version=2,
        run_id="synthetic-long",
        symbol="BTC-USDT-PERP",
        horizon=horizon,
        as_of=AS_OF,
        config=config,
        candles=candles(config.window_days * 24 + 24 if count is None else count),
    )


@pytest.mark.parametrize("horizon", ["24h", "72h"])
def test_long_targets_use_epoch_nonoverlapping_anchors_and_actual_horizon(horizon: Horizon) -> None:
    frozen = long_inputs(horizon)
    result = calculate_base_rate(frozen)
    hours = horizon_hours(horizon)
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    assert result.schema_version == 2 and result.horizon == horizon
    assert result.target_end == AS_OF + timedelta(hours=hours)
    assert result.window_start == AS_OF - timedelta(days=frozen.config.window_days)
    assert result.target_definition == base_rate_target_definition(horizon)
    assert result.matched_count >= 60 and result.counts["neutral"] == result.matched_count
    assert sum(Decimal(str(value)) for value in result.probabilities.values()) == 1
    assert result.return_abs_quantiles == {"q50": "0", "q90": "0", "q95": "0"}
    for sample in result.samples:
        assert (sample.anchor - epoch) % timedelta(hours=hours) == timedelta(0)
        assert sample.end == sample.anchor + timedelta(hours=hours)
        assert sample.end <= AS_OF and len(sample.source_ids) == 25 + hours
    assert all(
        first.end <= second.anchor
        for first, second in zip(result.samples, result.samples[1:], strict=False)
    )
    assert result.excluded_counts["missing_history"] == 0
    assert result.calibrated is False and result.historical_point_in_time is False


@pytest.mark.parametrize("horizon", ["24h", "72h"])
def test_long_minimum_does_not_substitute_overlapping_targets(horizon: Horizon) -> None:
    with pytest.raises(CoreError) as caught:
        calculate_base_rate(long_inputs(horizon, 1000))
    assert caught.value.code is ErrorCode.BASE_RATE_INSUFFICIENT
    assert caught.value.context["reason"] == "matching_samples_below_minimum"
    matched = caught.value.context["matched_count"]
    assert isinstance(matched, int) and matched < 60
    assert caught.value.context["minimum_matches"] == 60


@pytest.mark.parametrize("horizon,count", [("24h", 2000), ("72h", 6000)])
def test_actual_horizon_endpoint_drives_label_and_missing_target_is_not_interpolated(
    horizon: Horizon, count: int
) -> None:
    frozen = long_inputs(horizon, count)
    first = calculate_base_rate(frozen).samples[0]
    original = next(item for item in frozen.candles if item.close_at == first.end)
    changed = original.model_dump(mode="python")
    changed.update(close="90", low="90")
    changed["raw"] = (*original.raw[:3], "90", "90", *original.raw[5:])
    bars = tuple(
        HourlyCandle.model_validate(changed) if item == original else item
        for item in frozen.candles
    )
    updated = BaseRateInputs.model_validate({**frozen.model_dump(), "candles": bars})
    result = calculate_base_rate(updated)
    sample = next(item for item in result.samples if item.anchor == first.anchor)
    assert sample.return_rate == "-0.1" and sample.direction == "down"
    missing_close = first.anchor + timedelta(hours=horizon_hours(horizon) // 2)
    missing = BaseRateInputs.model_validate(
        {
            **frozen.model_dump(),
            "candles": tuple(item for item in bars if item.close_at != missing_close),
        }
    )
    gap_result = calculate_base_rate(missing)
    assert gap_result.eligible_count < result.eligible_count
    assert gap_result.excluded_counts["missing_target"] > result.excluded_counts["missing_target"]


@pytest.mark.parametrize("damage", ["schema", "horizon", "config", "boolean_schema"])
def test_long_input_schema_and_config_are_bound(damage: str) -> None:
    data = long_inputs("24h", 100).model_dump(mode="python")
    data.update(
        {
            "schema": {"schema_version": 1},
            "horizon": {"horizon": "72h"},
            "config": {"config": base_rate_config("4h")},
            "boolean_schema": {"schema_version": True},
        }[damage]
    )
    with pytest.raises(ValidationError):
        BaseRateInputs.model_validate(data)


@pytest.mark.parametrize("damage", ["schema", "target", "definition", "config"])
def test_result_cannot_claim_a_different_version_or_target(damage: str) -> None:
    result = calculate_base_rate(long_inputs("24h", 2000))
    data = result.model_dump(mode="python")
    data.update(
        {
            "schema": {"schema_version": 1},
            "target": {"target_end": AS_OF + timedelta(hours=4)},
            "definition": {"target_definition": base_rate_target_definition("4h")},
            "config": {"config": base_rate_config("4h")},
        }[damage]
    )
    with pytest.raises(ValidationError):
        BaseRateResult.model_validate(data)


@pytest.mark.parametrize("damage", ["equal_known", "nan", "legacy_schema"])
def test_public_calculation_revalidates_shallow_frozen_inputs(damage: str) -> None:
    frozen = long_inputs("24h", 2000)
    if damage == "legacy_schema":
        altered = frozen.model_copy(update={"schema_version": 1})
    else:
        item = frozen.candles[0]
        updates = {"known_at": frozen.as_of} if damage == "equal_known" else {"close": float("nan")}
        changed = item.model_copy(update=updates)
        altered = frozen.model_copy(update={"candles": (changed, *frozen.candles[1:])})
    with pytest.raises(CoreError) as caught:
        calculate_base_rate(altered)
    assert caught.value.code is ErrorCode.BASE_RATE_INSUFFICIENT
    assert caught.value.context["reason"] == "invalid_hourly_original"
