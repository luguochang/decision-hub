"""冻结小时原件的身份、原文和时点不能被解析宽松规则绕过。"""

from datetime import UTC, timedelta, timezone

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.base_rate import calculate_base_rate
from packages.core_v3.forecast.base_rate_models import (
    BaseRateConfig,
    BaseRateInputs,
    BaseRateResult,
    HourlyCandle,
)

from .test_base_rate import AS_OF, candles, inputs


@pytest.mark.parametrize("value", [True, 1.0])
def test_schema_and_config_versions_are_strict_integer_tags(value: object) -> None:
    with pytest.raises(ValidationError):
        BaseRateConfig.model_validate({"version": value})
    data = inputs().model_dump()
    data["schema_version"] = value
    with pytest.raises(ValidationError):
        BaseRateInputs.model_validate(data)


@pytest.mark.parametrize("field,value", [("close", "broken"), ("volume", "broken")])
def test_malformed_decimal_original_is_a_schema_validation_failure(field: str, value: str) -> None:
    data = candles()[0].model_dump()
    data[field] = value
    raw = list(data["raw"])
    raw[4 if field == "close" else 5] = value
    data["raw"] = tuple(raw)
    with pytest.raises(ValidationError):
        HourlyCandle.model_validate(data)


def test_original_timestamp_overflow_is_a_schema_validation_failure() -> None:
    data = candles()[0].model_dump()
    data["raw"] = ("9" * 100, *data["raw"][1:])
    with pytest.raises(ValidationError):
        HourlyCandle.model_validate(data)


def test_confirmed_candle_cannot_be_known_before_close_or_disagree_with_raw() -> None:
    candle = candles()[0]
    data = candle.model_dump()
    data["known_at"] = candle.close_at - timedelta(microseconds=1)
    with pytest.raises(ValidationError):
        HourlyCandle.model_validate(data)
    data = candle.model_dump()
    data["close"] = "100.0"
    with pytest.raises(ValidationError):
        HourlyCandle.model_validate(data)


def test_exact_asof_future_and_naive_input_times_are_rejected() -> None:
    data = candles()[0].model_dump()
    for known in (AS_OF, AS_OF + timedelta(microseconds=1)):
        data["known_at"] = known
        candle = HourlyCandle.model_validate(data)
        with pytest.raises(ValidationError):
            inputs((candle,))
    data["known_at"] = AS_OF.replace(tzinfo=None)
    with pytest.raises(ValidationError):
        HourlyCandle.model_validate(data)


def test_equivalent_utc_offsets_produce_the_same_frozen_manifest() -> None:
    original = inputs()
    offset = timezone(timedelta(hours=8))
    data = original.model_dump()
    data["as_of"] = AS_OF.astimezone(offset)
    data["candles"] = tuple(
        HourlyCandle.model_validate(
            {
                **candle.model_dump(),
                "open_at": candle.open_at.astimezone(offset),
                "known_at": candle.known_at.astimezone(offset),
            }
        )
        for candle in original.candles
    )
    normalized = BaseRateInputs.model_validate(data)
    assert normalized.manifest_sha256 == original.manifest_sha256
    assert normalized.as_of.tzinfo is UTC


def test_same_receipt_conflicting_originals_are_not_silently_selected() -> None:
    bars = candles()
    data = bars[0].model_dump()
    data.update(source_id="synthetic:conflict", close="99", low="99")
    data["raw"] = (bars[0].raw[0], "100", "100", "99", "99", *bars[0].raw[5:])
    conflict = HourlyCandle.model_validate(data)
    with pytest.raises(CoreError) as caught:
        calculate_base_rate(inputs((*bars, conflict)))
    assert caught.value.context["reason"] == "ambiguous_hourly_observation"


@pytest.mark.parametrize(
    "field",
    [
        "window_days",
        "warmup_hours",
        "volatility_hours",
        "horizon_hours",
        "minimum_matches",
        "probability_digits",
        "decimal_precision",
    ],
)
def test_fixed_integer_configuration_rejects_float_substitutes(field: str) -> None:
    data = BaseRateConfig().model_dump()
    data[field] = float(data[field])
    with pytest.raises(ValidationError):
        BaseRateConfig.model_validate(data)


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", True),
        ("matched_count", True),
        ("calibrated", 0),
        ("historical_point_in_time", 0),
    ],
)
def test_result_tags_counts_and_flags_preserve_json_types(field: str, value: object) -> None:
    data = calculate_base_rate(inputs()).model_dump()
    data[field] = value
    with pytest.raises(ValidationError):
        BaseRateResult.model_validate(data)


def test_probability_cannot_accept_boolean_as_a_number() -> None:
    data = calculate_base_rate(inputs()).model_dump()
    data["probabilities"] = {"up": True, "down": 0.0, "neutral": 0.0}
    with pytest.raises(ValidationError):
        BaseRateResult.model_validate(data)


def test_result_exposes_actual_observation_coverage_and_target_definition() -> None:
    result = calculate_base_rate(inputs())
    assert result.schema_version == 1
    assert result.observed_start == candles()[0].open_at
    assert result.observed_end == candles()[-1].close_at
    assert "4" in result.target_definition and "0.5%" in result.target_definition


def test_exact_hour_asof_uses_only_strictly_earlier_completed_hour() -> None:
    exact = AS_OF.replace(minute=0)
    bars = tuple(
        HourlyCandle.model_validate({**item.model_dump(), "known_at": exact - timedelta(seconds=1)})
        for item in candles()[:-1]
    )
    data = inputs(bars).model_dump()
    data["as_of"] = exact
    result = calculate_base_rate(BaseRateInputs.model_validate(data))
    assert result.reference_at == exact - timedelta(hours=1)
    assert result.target_end == exact + timedelta(hours=4)
