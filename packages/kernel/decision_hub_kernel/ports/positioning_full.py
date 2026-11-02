"""Independent full live semantics; frozen single-source V1 is not reinterpreted."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)

Truth = Literal["true", "false", "unknown"]
Venue = Literal["binance", "okx"]
State = Literal["A", "B", "C", "D"]


def full_thresholds() -> dict[str, float]:
    path = Path(__file__).resolve().parents[4] / "packs/positioning/full-thresholds.yaml"
    body = yaml.safe_load(path.read_text(encoding="utf-8"))
    if (
        body.get("schema_version") != "positioning-full-thresholds.v2"
        or body.get("feature_semantics") != "positioning-live-full.v2"
    ):
        raise ValueError("positioning_full_thresholds_contract_invalid")
    return {
        str(key): float(value)
        for key, value in body.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    }


def full_thresholds_sha256() -> str:
    path = Path(__file__).resolve().parents[4] / "packs/positioning/full-thresholds.yaml"
    return hashlib.sha256(path.read_bytes()).hexdigest()


class FundingObservationV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    symbol: Literal["BTCUSDT", "ETHUSDT"]
    venue: Venue
    kind: Literal["reference", "current"]
    rate: Decimal
    period_end: AwareDatetime
    available_at: AwareDatetime
    cadence_seconds: int | None = Field(default=None, gt=0)
    settlement_at: AwareDatetime | None = None
    source_url: str = Field(min_length=1)
    raw_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_evidence_kind: Literal[
        "raw_response", "verified_history_manifest", "verified_incremental_tail"
    ] = "raw_response"
    raw_fields: dict[str, str] = Field(default_factory=dict)

    @field_validator("period_end", "available_at", "settlement_at")
    @classmethod
    def utc(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None


class VenueFundingV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    reference_count: int = 0
    mean: float | None = None
    std: float | None = None
    z: float | None = None
    current_rate: float | None = None
    previous_rate: float | None = None
    cadence_seconds: int | None = None
    coverage_start: AwareDatetime | None = None
    coverage_end: AwareDatetime | None = None
    current_settlement_at: AwareDatetime | None = None
    previous_settlement_at: AwareDatetime | None = None


class FundingFeaturesV2(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    schema_version: Literal["positioning-funding.v2"] = "positioning-funding.v2"
    as_of: AwareDatetime
    f3: float | None = None
    f3_percentile: float | None = None
    funding: float | None = None
    funding_previous_24h: float | None = None
    paired_reference_count: int = 0
    per_venue: dict[Venue, VenueFundingV1]
    missing: tuple[str, ...] = ()
    semantics: Literal["current_indicative_vs_realized_history"] = (
        "current_indicative_vs_realized_history"
    )

    @model_validator(mode="after")
    def two_sources(self) -> FundingFeaturesV2:
        if set(self.per_venue) != {"binance", "okx"}:
            raise ValueError("positioning_funding_two_source_summaries_required")
        return self


class PositioningFullFeaturesV2(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    schema_version: Literal["positioning-full-features.v2"] = "positioning-full-features.v2"
    feature_semantics: Literal["positioning-live-full.v2"] = "positioning-live-full.v2"
    as_of: AwareDatetime
    values: dict[str, float | str | None]
    crowding: dict[Literal["long", "short"], float | None]
    state: Literal["A", "B", "C", "D", "none", "unknown"]
    state_conditions: dict[State, Truth]
    missing: tuple[str, ...]
    funding: FundingFeaturesV2
    liquidation_confirmation: dict[str, JsonValue]
    reasons: dict[str, str] = Field(default_factory=dict)
