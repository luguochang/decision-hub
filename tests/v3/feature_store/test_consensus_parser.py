"""共识值、指标身份和提供方时间语义不能由调用意愿代填。"""

from datetime import UTC, datetime
from decimal import Decimal, localcontext

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.consensus_parser import parse_consensus_row
from tests.v3.feature_store.test_consensus_support import KNOWN, METRIC, RAW


def parse(raw: dict[str, object]):
    return parse_consensus_row(
        raw,
        METRIC,
        known_at=KNOWN,
        source_uri="https://api.tradingeconomics.com/calendar",
        artifact_observation_id="a" * 64,
        row_index=0,
    )


def test_forecast_preserves_distinct_values_and_unknown_poll_statistics() -> None:
    item = parse(RAW)
    assert item.consensus is not None and item.consensus.value == "3.2"
    assert item.consensus.unit == "%" and item.consensus.base_value == Decimal("3.2")
    assert item.previous is not None and item.previous.value == "3.1"
    assert item.revised is not None and item.revised.value == "3.0"
    assert item.te_forecast is not None and item.te_forecast.value == "3.3"
    assert item.consensus_method == "provider_consensus"
    assert (item.median, item.analyst_count, item.distribution) == (None, None, None)
    assert item.seasonal_adjustment == "unknown" and item.release_stage == "unknown"
    assert item.provider_updated_at is None
    assert item.provider_updated_raw == RAW["LastUpdate"]
    assert item.scheduled_at == datetime(2026, 11, 12, 13, 30, tzinfo=UTC)


@pytest.mark.parametrize("missing", ["", None, "—"])
def test_missing_forecast_never_falls_back_to_te_forecast_or_previous(missing: object) -> None:
    assert parse({**RAW, "Forecast": missing}).consensus is None


@pytest.mark.parametrize("value", [True, 3.2, "NaN", "Infinity", "1e5", "3.2K", "3.2%%"])
def test_ambiguous_consensus_number_is_not_usable(value: object) -> None:
    with pytest.raises(CoreError):
        parse({**RAW, "Forecast": value})


def test_zero_is_real_consensus_and_k_is_scaled_exactly_once() -> None:
    assert parse({**RAW, "Forecast": "0%"}).consensus is not None
    metric = METRIC.model_copy(update={"unit": "K"})
    item = parse_consensus_row(
        {
            **RAW,
            "Forecast": "-145.25K",
            "Actual": "",
            "Previous": "",
            "Revised": "",
            "TEForecast": "",
            "Unit": "K",
        },
        metric,
        known_at=KNOWN,
        source_uri="https://api.tradingeconomics.com/calendar",
        artifact_observation_id="a" * 64,
        row_index=0,
    )
    assert item.consensus is not None
    assert item.consensus.value == "-145.25" and item.consensus.base_value == Decimal("-145250")


def test_unit_conversion_is_exact_independent_of_ambient_decimal_precision() -> None:
    spec = METRIC.model_copy(update={"unit": "K"})
    with localcontext() as context:
        context.prec = 6
        item = parse_consensus_row(
            {
                **RAW,
                "Forecast": "123456789012345678901234567890.25K",
                "Unit": "K",
                "Previous": "",
                "Revised": "",
                "TEForecast": "",
            },
            spec,
            known_at=KNOWN,
            source_uri="https://api.tradingeconomics.com/calendar",
            artifact_observation_id="a" * 64,
            row_index=0,
        )
        assert item.consensus is not None
        assert item.consensus.base_value == Decimal("123456789012345678901234567890250")


@pytest.mark.parametrize(
    "patch",
    [
        {"Event": "Core Inflation Rate YoY"},
        {"Event": "Inflation Rate MoM"},
        {"Country": "Canada"},
        {"Ticker": "FOREIGN"},
        {"Unit": "K"},
        {"Reference": ""},
        {"ReferenceDate": "not-a-date"},
        {"CalendarID": "conflicting"},
        {"DateSpan": True},
        {"Date": "invalid"},
    ],
)
def test_wrong_metric_or_malformed_identity_rejects(patch: dict[str, object]) -> None:
    with pytest.raises(CoreError):
        parse({**RAW, **patch})


def test_uppercase_calendar_id_is_supported_but_schedule_is_not_identity() -> None:
    raw = dict(RAW)
    del raw["CalendarId"]
    first = parse({**raw, "CalendarID": "synthetic-123"})
    later = parse({**RAW, "Date": "2026-11-13T13:30:00", "DateSpan": "1"})
    assert first.event_id == later.event_id == "synthetic-123"
    assert first.source_id == later.source_id and later.schedule_precision == "estimated"
    assert first.row_sha256 != later.row_sha256


def test_seasonality_requires_explicit_source_field_and_release_stage_comes_from_event() -> None:
    assert parse({**RAW, "SeasonalAdjustment": "SA"}).seasonal_adjustment == "SA"
    raw = {**RAW, "Event": "GDP Growth Rate QoQ Advance"}
    spec = METRIC.model_copy(update={"event": raw["Event"], "family": "GDP"})
    item = parse_consensus_row(
        raw,
        spec,
        known_at=KNOWN,
        source_uri="https://api.tradingeconomics.com/calendar",
        artifact_observation_id="a" * 64,
        row_index=0,
    )
    assert item.release_stage == "advance"


def test_naive_receipt_and_shallow_mutated_metric_fail_before_parsing() -> None:
    for time, spec in [
        (KNOWN.replace(tzinfo=None), METRIC),
        (KNOWN, METRIC.model_copy(update={"unit": float("nan")})),
    ]:
        with pytest.raises(CoreError):
            parse_consensus_row(
                RAW,
                spec,
                known_at=time,
                source_uri="https://api.tradingeconomics.com/calendar",
                artifact_observation_id="a" * 64,
                row_index=0,
            )
