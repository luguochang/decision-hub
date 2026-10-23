"""期限严格解析与新旧训练配置不可混淆；不涉及网络或实际市场。"""

import hashlib

import pytest
from pydantic import ValidationError

from packages.core_v3.forecast.base_rate import calculate_base_rate
from packages.core_v3.forecast.base_rate_models import (
    BaseRateConfig,
    base_rate_config,
    base_rate_target_definition,
    canonical_bytes,
)
from packages.core_v3.horizons import Horizon, horizon_hours, parse_horizon

from .test_base_rate import inputs


@pytest.mark.parametrize("value", [True, 4, 24.0, None, "24H", " 24h", "48h", b"24h"])
def test_only_three_exact_horizon_strings_are_accepted(value: object) -> None:
    with pytest.raises(ValueError):
        parse_horizon(value)


@pytest.mark.parametrize(
    "horizon,hours,days,version",
    [
        ("4h", 4, 365, 1),
        ("24h", 24, 365, 2),
        ("72h", 72, 730, 2),
    ],
)
def test_declared_configuration_for_each_horizon(
    horizon: Horizon,
    hours: int,
    days: int,
    version: int,
) -> None:
    assert parse_horizon(horizon) == horizon and horizon_hours(horizon) == hours
    config = base_rate_config(horizon)
    assert (config.version, config.horizon_hours, config.window_days) == (version, hours, days)
    assert config.minimum_matches == 60 and config.volatility_hours == 24
    assert config.warmup_hours == 25 and config.decimal_precision == 50
    assert f"as_of+{horizon}" in base_rate_target_definition(horizon)


@pytest.mark.parametrize(
    "change",
    [
        {"horizon_hours": 24},
        {"version": 2},
        {"version": 2, "horizon_hours": 72},
        {"version": True},
        {"version": 2, "horizon_hours": 24, "window_days": 730},
    ],
)
def test_configuration_version_window_and_horizon_must_match(change: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        BaseRateConfig.model_validate({**BaseRateConfig().model_dump(), **change})


def test_original_default_configuration_bytes_and_target_are_unchanged() -> None:
    original = {
        "version": 1,
        "window_days": 365,
        "warmup_hours": 25,
        "volatility_hours": 24,
        "horizon_hours": 4,
        "minimum_matches": 60,
        "probability_digits": 6,
        "decimal_precision": 50,
        "neutral_threshold": "0.005",
        "regime_quantiles": ["0.33", "0.67"],
        "quantile_method": "R7_linear",
        "volatility_method": "sqrt_sum_squared_simple_returns",
    }
    assert base_rate_config("4h").model_dump(mode="json") == original
    assert base_rate_config("4h").sha256 == hashlib.sha256(canonical_bytes(original)).hexdigest()
    assert base_rate_target_definition("4h") == (
        "历史按UTC每4小时锚收盘至4小时后收盘，±0.5%含边界为neutral；当前目标截止as_of+4h"
    )


def test_old_four_hour_input_and_result_canonical_bytes_remain_identical() -> None:
    frozen = inputs()
    assert (
        frozen.manifest_sha256 == "9c33c40e836f65a239702728cffed2de41d51e6ed8abae5ad5ff1334480f9243"
    )
    result = calculate_base_rate(frozen)
    assert hashlib.sha256(canonical_bytes(result.model_dump(mode="json"))).hexdigest() == (
        "6fa8cecd29522f5aa35490c66abf23192eaa3159ece860036c93cdaa33528432"
    )
