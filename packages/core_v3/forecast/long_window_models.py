"""新长周期的已声明窗口与未知边界；旧4h材料不增加任何字段。"""

import hashlib
from datetime import datetime, timedelta
from typing import Literal, Self, cast

from pydantic import Field, field_validator, model_validator

from packages.core_v3.forecast.base_rate_models import BaseRateModel, canonical_bytes, utc
from packages.core_v3.horizons import Horizon, horizon_hours
from packages.core_v3.research.state_machine import JsonValue


def _weekend(start: datetime, end: datetime) -> bool:
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= end:
        if day.weekday() >= 5:
            return True
        day += timedelta(days=1)
    return False


def _windows(at: datetime, hours: int) -> dict[str, datetime]:
    return {
        "target_end": at + timedelta(hours=hours),
        "minute_window_start": at - timedelta(hours=4),
        "minute_window_end": at,
        "hourly_window_start": at - timedelta(hours=hours),
        "hourly_window_end": at,
        "funding_window_start": at - timedelta(hours=max(24, hours)),
        "funding_window_end": at,
    }


class LongWindowContext(BaseRateModel):
    schema_version: Literal[1] = 1
    run_id: str = Field(min_length=1)
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Literal["24h", "72h"]
    as_of: datetime
    target_end: datetime
    crosses_utc_weekend: bool
    minute_window_start: datetime
    minute_window_end: datetime
    hourly_window_start: datetime
    hourly_window_end: datetime
    funding_window_start: datetime
    funding_window_end: datetime
    calendar_coverage: Literal["not_connected"] = "not_connected"
    event_overlap: Literal["unknown"] = "unknown"
    liquidity: Literal["not_measured"] = "not_measured"
    weekend_impact: Literal["unknown"] = "unknown"

    @field_validator(
        "as_of",
        "target_end",
        "minute_window_start",
        "minute_window_end",
        "hourly_window_start",
        "hourly_window_end",
        "funding_window_start",
        "funding_window_end",
    )
    @classmethod
    def utc_times(cls, value: datetime) -> datetime:
        return utc(value)

    @model_validator(mode="after")
    def exact_windows(self) -> Self:
        windows = _windows(self.as_of, horizon_hours(self.horizon))
        if not self.run_id.strip() or any(
            getattr(self, key) != value for key, value in windows.items()
        ):
            raise ValueError("长周期上下文的研究身份或声明窗口不一致。")
        if self.crosses_utc_weekend is not _weekend(self.as_of, self.target_end):
            raise ValueError("周末交集必须按UTC闭区间的实际时钟推导。")
        return self

    @property
    def sha256(self) -> str:
        return hashlib.sha256(canonical_bytes(self.model_dump(mode="json"))).hexdigest()


def build_long_window_context(
    *,
    run_id: str,
    symbol: str,
    horizon: Horizon,
    as_of: datetime,
) -> LongWindowContext:
    if horizon == "4h":
        raise ValueError("旧4h研究不增加长周期上下文。")
    at = utc(as_of)
    windows = _windows(at, horizon_hours(horizon))
    return LongWindowContext.model_validate(
        {
            "run_id": run_id,
            "symbol": symbol,
            "horizon": horizon,
            "as_of": at,
            "crosses_utc_weekend": _weekend(at, windows["target_end"]),
            **windows,
        }
    )


def long_window_binding(
    *,
    run_id: str,
    symbol: str,
    horizon: Horizon,
    as_of: datetime,
) -> dict[str, JsonValue]:
    if horizon == "4h":
        return {}
    value = build_long_window_context(run_id=run_id, symbol=symbol, horizon=horizon, as_of=as_of)
    return {
        "long_window": cast(dict[str, JsonValue], value.model_dump(mode="json")),
        "long_window_sha256": value.sha256,
    }


def validate_long_window_binding(
    manifest: dict[str, JsonValue],
    *,
    run_id: str,
    symbol: str,
    horizon: Horizon,
    as_of: datetime,
    target_end: datetime,
) -> LongWindowContext | None:
    at, end = utc(as_of), utc(target_end)
    if end != at + timedelta(hours=horizon_hours(horizon)):
        raise ValueError("长周期绑定目标时钟与期限不一致。")
    if horizon == "4h":
        if {"long_window", "long_window_sha256"} & manifest.keys():
            raise ValueError("旧4h研究不能混入新长周期材料。")
        return None
    raw = manifest.get("long_window")
    actual = LongWindowContext.model_validate_json(canonical_bytes(raw))
    expected = build_long_window_context(run_id=run_id, symbol=symbol, horizon=horizon, as_of=at)
    if (
        actual != expected
        or manifest.get("long_window_sha256") != actual.sha256
        or canonical_bytes(raw) != canonical_bytes(actual.model_dump(mode="json"))
    ):
        raise ValueError("长周期上下文或指纹未绑定当前研究完整原件。")
    return actual
