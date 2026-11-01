"""Public positioning observations; unavailable metrics never become zero values."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

PositioningVenue = Literal["binance", "okx", "bybit", "deribit"]
PositioningMetric = Literal[
    "oi_value", "global_ls_ratio", "top_ls_ratio", "taker_ratio", "funding_rate",
    "basis", "dvol", "liq_long_1h", "liq_short_1h",
]
PositioningUnit = Literal["USD", "USDT", "ratio", "rate", "index_points"]
PositioningError = Literal[
    "provider_timeout", "provider_rate_limited", "provider_upstream_unavailable",
    "provider_request_rejected", "provider_transport_unavailable", "provider_output_invalid",
]
SOURCE_TIME_LEAD_TOLERANCE_SECONDS = 30


class PositioningSnapshotV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    symbol: Literal["BTCUSDT", "ETHUSDT"]
    venue: PositioningVenue
    metric: PositioningMetric
    status: Literal["ok", "partial", "error"]
    value: Decimal | None = None
    unit: PositioningUnit
    period_end: AwareDatetime | None = None
    fetched_at: AwareDatetime
    source_url: str = Field(min_length=1)
    raw_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    raw_values: tuple[tuple[str, Decimal], ...] = ()
    clock_skew_seconds: float | None = None
    coverage_start: AwareDatetime | None = None
    coverage_end: AwareDatetime | None = None
    error_code: PositioningError | None = None
    error_message: str | None = None

    @field_validator("period_end", "fetched_at", "coverage_start", "coverage_end")
    @classmethod
    def utc(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None

    @model_validator(mode="after")
    def valid(self) -> PositioningSnapshotV1:
        if self.status in {"ok", "partial"}:
            if (self.value is None or self.period_end is None or self.raw_sha256 is None
                    or self.error_code is not None or self.error_message is not None):
                raise ValueError("positioning_success_metadata_required")
            if self.period_end > self.fetched_at + timedelta(
                    seconds=SOURCE_TIME_LEAD_TOLERANCE_SECONDS):
                raise ValueError("positioning_future_period")
            if self.metric not in {"funding_rate", "basis"} and self.value < 0:
                raise ValueError("positioning_negative_value")
        elif (self.value is not None or self.period_end is not None
              or not self.error_code or not self.error_message):
            raise ValueError("positioning_error_metadata_required")
        if any(not value.is_finite() for _, value in self.raw_values):
            raise ValueError("positioning_original_value_invalid")
        if self.status == "partial" and self.metric not in {"liq_long_1h", "liq_short_1h"}:
            raise ValueError("positioning_partial_requires_liquidation")
        if (self.coverage_start is None) != (self.coverage_end is None):
            raise ValueError("positioning_coverage_pair_required")
        if self.coverage_start is not None and self.coverage_end is not None:
            if self.coverage_start > self.coverage_end or self.coverage_end > self.fetched_at + (
                    timedelta(seconds=SOURCE_TIME_LEAD_TOLERANCE_SECONDS)):
                raise ValueError("positioning_coverage_invalid")
        return self
