"""Full live observation contracts, distinct from frozen research proxy risk v1."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from .positioning_full import full_thresholds
from .positioning_risk import RuleId

FULL_SEMANTICS = "positioning-live-full.v2"
Truth = Literal["true", "false", "unknown"]


class PositioningRiskConditionV2(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    schema_version: Literal["positioning-risk-condition.v2"] = "positioning-risk-condition.v2"
    feature_semantics: Literal["positioning-live-full.v2"] = FULL_SEMANTICS
    scope_id: str = Field(pattern=r"^positioning:(BTCUSDT|ETHUSDT)$")
    rule_id: RuleId
    threshold: float | None = Field(default=None, ge=0, le=1)
    confirmation_count: int = Field(default=2, ge=1, le=60)
    cooldown_seconds: int = Field(default=7200, ge=0)
    evaluation_seconds: int = Field(default=300, ge=60)
    expires_after_seconds: int = Field(default=900, ge=60)
    hysteresis: float = Field(default=0.05, ge=0, le=1)

    @model_validator(mode="after")
    def defaults(self) -> PositioningRiskConditionV2:
        if self.threshold is None:
            object.__setattr__(self, "threshold", full_thresholds()["crowding_high"])
        if "confirmation_count" not in self.model_fields_set and not self.rule_id.startswith(
            "crowding."
        ):
            object.__setattr__(self, "confirmation_count", 1)
        return self


class PositioningRiskInputV2(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    schema_version: Literal["positioning-risk-input.v2"] = "positioning-risk-input.v2"
    feature_semantics: Literal["positioning-live-full.v2"] = FULL_SEMANTICS
    scope_id: str = Field(pattern=r"^positioning:(BTCUSDT|ETHUSDT)$")
    as_of: AwareDatetime
    data_as_of: AwareDatetime | None
    source_times: dict[str, datetime | None]
    features: dict[str, float | str | None]
    long_crowding: float | None = Field(default=None, ge=0, le=1)
    short_crowding: float | None = Field(default=None, ge=0, le=1)
    state: Literal["A", "B", "C", "D", "none", "unknown"]
    validated_states: tuple[Literal["A", "B", "C", "D"], ...] = ()
    state_conditions: dict[Literal["A", "B", "C", "D"], Truth] = Field(default_factory=dict)
    liquidation_long_1h: float | None = Field(default=None, ge=0)
    liquidation_short_1h: float | None = Field(default=None, ge=0)
    liquidation_percentile99: float | None = Field(default=None, gt=0)
    liquidation_reference_hours: int = Field(default=0, ge=0)
    liquidation_complete: bool = False
    liquidation_reference: dict[str, Any] = Field(default_factory=dict)
    input_ref: str
    input_hash: str = Field(pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def observations(self) -> PositioningRiskInputV2:
        if any(at is not None and at.utcoffset() is None for at in self.source_times.values()):
            raise ValueError("positioning_source_timezone_required")
        return self
