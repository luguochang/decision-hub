"""数值关系、冻结清单与事实层输出；不含资产概率或下单许可。"""

from datetime import datetime
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from packages.core_v3.events.models import CalendarEventView
from packages.core_v3.feature_store.calendar_models import Sha256
from packages.core_v3.feature_store.consensus_models import EconomicConsensusObservation, digest
from packages.core_v3.feature_store.release_models import (
    MetricIdentity,
    MetricMapping,
    ReleaseModel,
    SourceValue,
    numeric_text,
)


class ScenarioPolicy(ReleaseModel):
    schema_version: Literal[1] = 1
    policy_id: str = Field(min_length=1)
    version: int = Field(ge=1, strict=True)
    configured_at: datetime
    kind: Literal["numeric_sign_zero_band_v1"] = "numeric_sign_zero_band_v1"
    epsilon: Literal["0"] = "0"
    required_metric_ids: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len(set(self.required_metric_ids)) != len(self.required_metric_ids):
            raise ValueError("必需指标不能重复。")
        return self


class MetricInput(ReleaseModel):
    identity: MetricIdentity
    actual_identity: MetricIdentity | None
    actual: str | None
    consensus: str | None
    actual_observation_id: Sha256 | None
    consensus_observation_id: Sha256 | None
    source_conflict: bool = False

    @field_validator("actual", "consensus")
    @classmethod
    def numbers(cls, value: str | None) -> str | None:
        return None if value is None else numeric_text(value)


class MetricSurprise(ReleaseModel):
    metric_id: str
    actual_observation_id: Sha256 | None
    consensus_observation_id: Sha256 | None
    actual: str | None
    consensus: str | None
    difference: str | None
    difference_unit: Literal["percentage_points", "basis_points", "base_quantity"]
    relation: Literal["above_consensus", "below_consensus", "in_line_numeric"] | None
    reason: str | None
    median: None = None
    z_score: None = None


class Comparison(ReleaseModel):
    metrics: tuple[MetricSurprise, ...]
    required: int = Field(ge=1, strict=True)
    covered: int = Field(ge=0, strict=True)
    status: Literal["complete", "partial", "unavailable", "source_conflict", "qualitative_only"]
    vector: Literal["all_above", "all_below", "all_inline", "mixed"] | None


class FrozenMetric(ReleaseModel):
    mapping: MetricMapping
    mapping_observation_id: Sha256
    consensus: EconomicConsensusObservation | None
    reason: Literal["missing_consensus"] | None


class PreEventFreeze(ReleaseModel):
    schema_version: Literal[1] = 1
    pre_run_id: str
    cutoff: datetime
    archive_written_at: datetime
    calendar: CalendarEventView
    policy: ScenarioPolicy
    policy_observation_id: Sha256
    metrics: tuple[FrozenMetric, ...]

    @model_validator(mode="after")
    def timeline(self) -> Self:
        scheduled = self.calendar.schedule.scheduled_at
        if scheduled is None or not self.cutoff <= self.archive_written_at < scheduled:
            raise ValueError("事前冻结必须发生在真实决策时点之后、公布之前。")
        return self

    @property
    def sha256(self) -> str:
        return digest(self.model_dump(mode="json"))


class ActualSnapshot(ReleaseModel):
    schema_version: Literal[1] = 1
    post_run_id: str
    post_as_of: datetime
    pre_freeze_sha256: Sha256
    archive_written_at: datetime
    actuals: tuple[SourceValue, ...]
    previous_snapshot_id: Sha256 | None = None

    @property
    def sha256(self) -> str:
        return digest(self.model_dump(mode="json"))


class PublicationWindow(ReleaseModel):
    earliest: datetime
    latest: datetime
    evidence_observation_id: Sha256

    @model_validator(mode="after")
    def interval(self) -> Self:
        if self.latest < self.earliest:
            raise ValueError("公布时钟区间倒置。")
        return self


class ScenarioAssessment(ReleaseModel):
    schema_version: Literal[1] = 1
    pre_freeze_sha256: Sha256
    actual_snapshot_sha256: Sha256
    policy_sha256: Sha256
    facts_observation_id: Sha256
    comparison: Comparison
    assessment_completed_at: datetime
    archive_written_at: datetime
    bulletin_persisted_at: datetime
    latency_lower_seconds: str | None
    latency_upper_seconds: str | None
    within_five_minutes: bool | None
    publication_proof_id: Sha256 | None
    vintage: Literal["current_observation"] = "current_observation"

    @property
    def sha256(self) -> str:
        return digest(self.model_dump(mode="json"))


class ScenarioFacts(ReleaseModel):
    schema_version: Literal[1] = 1
    pre_freeze_observation_id: Sha256
    actual_snapshot_observation_id: Sha256
    pre_freeze_sha256: Sha256
    actual_snapshot_sha256: Sha256
    policy_sha256: Sha256
    comparison: Comparison
    assessment_completed_at: datetime
    archive_written_at: datetime
