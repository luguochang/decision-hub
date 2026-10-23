"""显式合成条件；不把数据层校验当成行情谓词计算。"""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from packages.core_v3.monitoring.models import MonitorSpec, PriceCrossing, TimeReached


def manual_spec() -> dict[str, object]:
    return {
        "label": "BTC 跌破阈值后复查",
        "origin": "manual_price",
        "symbol": "BTC-USDT-PERP",
        "horizon": "24h",
        "condition": {"kind": "price_crossing", "direction": "below", "threshold": "80000"},
        "create_followup": True,
    }


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-1", "0", 80000.0, True, " 80000"])
def test_price_requires_finite_positive_unmodified_decimal_string(value: object) -> None:
    raw = manual_spec()
    raw["condition"] = {"kind": "price_crossing", "direction": "below", "threshold": value}
    with pytest.raises(ValidationError):
        MonitorSpec.model_validate(raw)


@pytest.mark.parametrize("attack", ["horizon", "range", "clock", "origin", "interval", "secret"])
def test_invalid_definition_is_rejected(attack: str) -> None:
    raw = manual_spec()
    if attack == "horizon":
        raw["horizon"] = "48h"
    elif attack == "range":
        raw["condition"] = {"kind": "price_range", "lower": "9", "upper": "8"}
    elif attack == "clock":
        raw["origin"] = "manual_time"
        raw["condition"] = {"kind": "time_reached", "at": datetime(2026, 1, 1)}
    elif attack == "origin":
        raw["origin"] = "report_plan"
    elif attack == "interval":
        raw["interval_seconds"] = 59
    else:
        raw["notifications"] = ({"channel": "webhook", "profile_id": "https://x/?token=s"},)
    with pytest.raises(ValidationError):
        MonitorSpec.model_validate(raw)


def test_manual_crossing_has_no_fake_report_and_preserves_price_precision() -> None:
    raw = manual_spec()
    raw["condition"] = {
        "kind": "price_crossing",
        "direction": "below",
        "threshold": "80000.000000000000000001",
    }
    parsed = MonitorSpec.model_validate(raw)
    assert parsed.source_report is None
    assert isinstance(parsed.condition, PriceCrossing)
    assert parsed.condition.threshold == "80000.000000000000000001"
    assert parsed.interval_seconds == 60
    assert parsed.origin == "manual_price"


def test_time_condition_normalizes_utc() -> None:
    parsed = MonitorSpec.model_validate(
        {
            **manual_spec(),
            "origin": "manual_time",
            "condition": {"kind": "time_reached", "at": datetime(2026, 1, 1, tzinfo=UTC)},
        }
    )
    assert isinstance(parsed.condition, TimeReached)
    assert parsed.condition.at == datetime(2026, 1, 1, tzinfo=UTC)
