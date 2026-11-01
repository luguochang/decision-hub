"""Versioned positioning risk inputs, separate from spot price conditions."""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

RuleId = Literal[
    "crowding.long.high",
    "crowding.short.high",
    "deleverage.done",
    "vol.compression",
    "liquidation.spike",
    "data.stale",
]


def thresholds() -> dict[str, float]:
    path = Path(__file__).resolve().parents[4] / "packs/positioning/thresholds.v1.yaml"
    return {str(k): float(v) for k, v in yaml.safe_load(path.read_text(encoding="utf-8")).items()}


class PositioningRiskConditionV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    schema_version: Literal["positioning-risk-condition.v1"] = "positioning-risk-condition.v1"
    scope_id: str = Field(pattern=r"^positioning:(BTCUSDT|ETHUSDT)$")
    rule_id: RuleId
    threshold: float | None = Field(default=None, ge=0, le=1)
    confirmation_count: int = Field(default=2, ge=1, le=60)
    cooldown_seconds: int = Field(default=7200, ge=0)
    evaluation_seconds: int = Field(default=300, ge=60)
    expires_after_seconds: int = Field(default=900, ge=60)
    hysteresis: float = Field(default=0.05, ge=0, le=1)

    @model_validator(mode="after")
    def defaults(self) -> PositioningRiskConditionV1:
        if self.threshold is None:
            object.__setattr__(self, "threshold", thresholds()["crowding_high"])
        if "confirmation_count" not in self.model_fields_set and not self.rule_id.startswith(
            "crowding."
        ):
            object.__setattr__(self, "confirmation_count", 1)
        return self


class PositioningRiskInputV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    schema_version: Literal["positioning-risk-input.v1"] = "positioning-risk-input.v1"
    scope_id: str
    as_of: AwareDatetime
    data_as_of: AwareDatetime | None
    source_times: dict[str, datetime | None]
    features: dict[str, float | str | None]
    long_crowding: float | None = Field(default=None, ge=0, le=1)
    short_crowding: float | None = Field(default=None, ge=0, le=1)
    state: Literal["A", "B", "C", "D", "none", "unknown"]
    validated_states: tuple[Literal["A", "B", "C", "D"], ...] = ()
    liquidation_long_1h: float | None = Field(default=None, ge=0)
    liquidation_short_1h: float | None = Field(default=None, ge=0)
    liquidation_percentile99: float | None = Field(default=None, gt=0)
    liquidation_reference_hours: int = Field(default=0, ge=0)
    liquidation_complete: bool = False
    input_ref: str
    input_hash: str = Field(pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def observations(self) -> PositioningRiskInputV1:
        if any(t is not None and t.utcoffset() is None for t in self.source_times.values()):
            raise ValueError("positioning_source_timezone_required")
        if any(isinstance(v, float) and not math.isfinite(v) for v in self.features.values()):
            raise ValueError("positioning_features_not_finite")
        return self
