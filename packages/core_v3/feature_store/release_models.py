"""公布事实的精确身份；unknown 是未证明，不能成为相等的证据。"""

import re
from datetime import datetime
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from packages.core_v3.feature_store.calendar_models import CalendarModel, Sha256
from packages.core_v3.feature_store.consensus_models import (
    EconomicFamily,
    MetricSpec,
    ReportedUnit,
    utc,
)


class ReleaseModel(CalendarModel):
    @field_validator(
        "cutoff",
        "archive_written_at",
        "post_as_of",
        "assessment_completed_at",
        "bulletin_persisted_at",
        "earliest",
        "latest",
        check_fields=False,
    )
    @classmethod
    def clocks(cls, value: datetime) -> datetime:
        return utc(value)


class MetricIdentity(ReleaseModel):
    metric_id: str = Field(min_length=1)
    family: EconomicFamily
    release_id: str = Field(min_length=1)
    reference_period: str = Field(min_length=1)
    seasonal_adjustment: Literal["SA", "NSA", "not_applicable", "unknown"]
    statistical_basis: Literal[
        "headline_mom",
        "headline_yoy",
        "core_mom",
        "core_yoy",
        "employment_change",
        "unemployment_rate",
        "wage_mom",
        "real_qoq_annualized",
        "real_yoy",
        "nominal_qoq_annualized",
        "nominal_yoy",
        "target_rate",
        "statement_text",
        "unknown",
    ]
    phase: Literal[
        "initial",
        "advance",
        "second",
        "third",
        "revised",
        "decision",
        "statement",
        "press_conference",
        "unknown",
    ]
    unit: ReportedUnit
    rate_basis: Literal["not_applicable", "target_lower", "target_upper", "policy_rate", "unknown"]

    @field_validator("metric_id", "release_id", "reference_period")
    @classmethod
    def exact_text(cls, value: str) -> str:
        if value != value.strip() or not value.isprintable():
            raise ValueError("身份必须使用明确、规范的原文。")
        if value.lower() == "unknown" and value != "unknown":
            raise ValueError("未知身份必须显式写为 unknown。")
        return value

    @property
    def proven(self) -> bool:
        if (
            self.family == "FOMC"
            and self.phase == "decision"
            and self.rate_basis == "not_applicable"
        ):
            return False
        return all(
            value != "unknown"
            for value in (
                self.reference_period,
                self.release_id,
                self.seasonal_adjustment,
                self.statistical_basis,
                self.phase,
                self.rate_basis,
            )
        )


class MetricMapping(ReleaseModel):
    schema_version: Literal[1] = 1
    mapping_id: str = Field(min_length=1)
    configured_at: datetime
    identity: MetricIdentity
    provider_event_id: str = Field(min_length=1)
    provider_reference: str = Field(min_length=1)
    provider_reference_date: str = Field(min_length=1)
    metric: MetricSpec
    supporting_observation_ids: tuple[Sha256, ...] = Field(min_length=1)

    @field_validator("provider_reference_date")
    @classmethod
    def exact_period_date(cls, value: str) -> str:
        datetime.fromisoformat(value)
        return value

    @model_validator(mode="after")
    def binding(self) -> Self:
        if (self.identity.metric_id, self.identity.family, self.identity.unit) != (
            self.metric.metric_id,
            self.metric.family,
            self.metric.unit,
        ):
            raise ValueError("指标映射的完整身份不一致。")
        return self


class SourceValue(ReleaseModel):
    identity: MetricIdentity
    value: str | None
    observation_id: Sha256
    known_at: datetime
    scheduled_at: datetime
    source_rank: Literal["secondary"] = "secondary"
    vintage: Literal["current_observation"] = "current_observation"
    publication_proof_id: None = None


def numeric_text(value: str) -> str:
    if re.fullmatch(r"-?\d+(?:\.\d+)?", value) is None or len(value) > 100:
        raise ValueError("数值必须为有限十进制原字符串。")
    return value
