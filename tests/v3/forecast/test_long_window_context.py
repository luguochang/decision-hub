"""长窗口声明绑定真实目标和已声明时窗，未知资料不能改写为零影响。"""

from datetime import UTC, datetime, timedelta, timezone
from typing import Literal, cast

import pytest
from pydantic import ValidationError

from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.long_window_models import (
    LongWindowContext,
    build_long_window_context,
    long_window_binding,
    validate_long_window_binding,
)
from packages.core_v3.research.state_machine import JsonValue

START = datetime(2026, 1, 2, tzinfo=UTC)


def arguments(horizon: Literal["4h", "24h", "72h"] = "24h") -> dict[str, JsonValue]:
    return long_window_binding(
        run_id="synthetic-window", symbol="BTC-USDT-PERP", horizon=horizon, as_of=START
    )


@pytest.mark.parametrize("horizon,hours", [("24h", 24), ("72h", 72)])
def test_long_context_has_exact_identity_windows_and_explicit_unknowns(
    horizon: Literal["24h", "72h"], hours: int
) -> None:
    value = build_long_window_context(
        run_id="synthetic-window", symbol="BTC-USDT-PERP", horizon=horizon, as_of=START
    )
    assert value.target_end == START + timedelta(hours=hours)
    assert value.minute_window_start == START - timedelta(hours=4)
    assert value.hourly_window_start == START - timedelta(hours=hours)
    assert value.funding_window_start == START - timedelta(hours=max(24, hours))
    assert value.minute_window_end == value.hourly_window_end == value.funding_window_end == START
    assert value.crosses_utc_weekend is True
    assert value.calendar_coverage == "not_connected" and value.event_overlap == "unknown"
    assert value.liquidity == "not_measured" and value.weekend_impact == "unknown"
    manifest = arguments(horizon)
    assert set(manifest) == {"long_window", "long_window_sha256"}
    assert manifest["long_window"] == value.model_dump(mode="json")
    assert manifest["long_window_sha256"] == digest(manifest["long_window"])
    assert (
        validate_long_window_binding(
            manifest,
            run_id=value.run_id,
            symbol=value.symbol,
            horizon=horizon,
            as_of=START,
            target_end=value.target_end,
        )
        == value
    )


@pytest.mark.parametrize(
    "start,expected",
    [
        (datetime(2026, 1, 1, tzinfo=UTC), False),
        (START, True),
        (datetime(2026, 1, 3, tzinfo=UTC), True),
        (datetime(2026, 1, 4, tzinfo=UTC), True),
        (datetime(2026, 1, 5, tzinfo=UTC), False),
    ],
)
def test_weekend_intersection_is_utc_and_closed_at_target(start: datetime, expected: bool) -> None:
    value = build_long_window_context(
        run_id="synthetic-window",
        symbol="BTC-USDT-PERP",
        horizon="24h",
        as_of=start.astimezone(timezone(timedelta(hours=8))),
    )
    assert value.crosses_utc_weekend is expected and value.as_of == start


@pytest.mark.parametrize(
    "field,value",
    [
        ("run_id", "other"),
        ("symbol", "ETH-USDT-PERP"),
        ("horizon", "72h"),
        ("crosses_utc_weekend", False),
        ("calendar_coverage", "no_events"),
        ("event_overlap", "none"),
        ("liquidity", "normal"),
        ("weekend_impact", "zero"),
        ("schema_version", True),
        ("schema_version", 1.0),
        ("minute_window_start", START.isoformat()),
        ("hourly_window_start", (START - timedelta(hours=4)).isoformat()),
        ("funding_window_end", (START + timedelta(seconds=1)).isoformat()),
    ],
)
def test_even_rehashed_forged_context_is_not_accepted(field: str, value: JsonValue) -> None:
    manifest = arguments()
    context = cast(dict[str, JsonValue], manifest["long_window"])
    context[field] = value
    manifest["long_window_sha256"] = digest(context)
    with pytest.raises((ValidationError, ValueError)):
        validate_long_window_binding(
            manifest,
            run_id="synthetic-window",
            symbol="BTC-USDT-PERP",
            horizon="24h",
            as_of=START,
            target_end=START + timedelta(hours=24),
        )


def test_four_hour_binding_is_empty_and_cannot_take_a_long_context() -> None:
    assert arguments("4h") == {}
    assert (
        validate_long_window_binding(
            {},
            run_id="synthetic-window",
            symbol="BTC-USDT-PERP",
            horizon="4h",
            as_of=START,
            target_end=START + timedelta(hours=4),
        )
        is None
    )
    with pytest.raises(ValueError):
        validate_long_window_binding(
            arguments(),
            run_id="synthetic-window",
            symbol="BTC-USDT-PERP",
            horizon="4h",
            as_of=START,
            target_end=START + timedelta(hours=4),
        )


def test_context_rejects_naive_clocks_and_missing_or_wrong_hash() -> None:
    with pytest.raises(ValueError):
        build_long_window_context(
            run_id="synthetic-window",
            symbol="BTC-USDT-PERP",
            horizon="24h",
            as_of=START.replace(tzinfo=None),
        )
    for broken in ({}, {**arguments(), "long_window_sha256": "0" * 64}):
        with pytest.raises(ValueError):
            validate_long_window_binding(
                broken,
                run_id="synthetic-window",
                symbol="BTC-USDT-PERP",
                horizon="24h",
                as_of=START,
                target_end=START + timedelta(hours=24),
            )
    with pytest.raises(ValidationError):
        LongWindowContext.model_validate({"schema_version": 1})
