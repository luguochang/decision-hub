"""已公开报告的紧凑业务视图，原始训练材料和会话日志由JSON导出承载。"""

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate_models import canonical_bytes, utc
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.reporting.snapshot_models import ResearchSnapshot
from packages.core_v3.reporting.storage import StoredReport
from packages.core_v3.research.evidence_models import EvidenceBundle
from packages.core_v3.research.review_models import ReviewDecision, ReviewResponse


class ReportSource(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    observation_id: str = Field(pattern="^[0-9a-f]{64}$")
    source_id: str = Field(min_length=1)
    source_uri: str = Field(min_length=1)
    known_at: datetime
    content_sha256: str = Field(pattern="^[0-9a-f]{64}$")

    @field_validator("known_at")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc(value)


class ReportView(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)
    report_id: str
    run_id: str
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Literal["4h", "24h", "72h"]
    as_of: datetime
    target_end: datetime
    created_at: datetime
    plan: PlanBundle
    evidence: EvidenceBundle
    review: ReviewResponse
    sources: tuple[ReportSource, ...]

    @field_validator("as_of", "target_end", "created_at")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc(value)

    @field_validator("report_id", "run_id")
    @classmethod
    def nonempty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("报告与研究身份不能为空。")
        return value

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (
            (self.run_id, self.symbol, self.horizon, self.as_of, self.target_end)
            != (
                self.plan.run_id,
                self.plan.symbol,
                self.plan.horizon,
                self.plan.as_of,
                self.plan.target_end,
            )
            or (
                self.evidence.run_id,
                self.evidence.symbol,
                self.evidence.horizon,
                self.evidence.as_of,
            )
            != (self.run_id, self.symbol, self.horizon, self.as_of)
            or self.review.verdict != "approve"
        ):
            raise ValueError("报告须属于同一完整研究并有实际审核通过结论。")
        sources = {item.observation_id: item for item in self.sources}
        if (
            len(sources) != len(self.sources)
            or set(sources) != {item.artifact_observation_id for item in self.evidence.items}
            or any(
                (
                    sources[item.artifact_observation_id].source_id,
                    sources[item.artifact_observation_id].known_at,
                )
                != (item.source_id, item.known_at)
                for item in self.evidence.items
            )
        ):
            raise ValueError("报告来源须逐项覆盖实际证据观察。")
        return self


def _sources(snapshot: ResearchSnapshot, evidence: EvidenceBundle) -> tuple[ReportSource, ...]:
    originals = {item.observation_id: item for item in snapshot.body.artifacts}
    result: dict[str, ReportSource] = {}
    for item in evidence.items:
        original = originals.get(item.artifact_observation_id)
        if original is None or (original.source_id, original.known_at) != (
            item.source_id,
            item.known_at,
        ):
            raise ValueError("快照未包含证据实际引用的来源观察。")
        result[original.observation_id] = ReportSource(
            observation_id=original.observation_id,
            source_id=original.source_id,
            source_uri=original.source_uri,
            known_at=original.known_at,
            content_sha256=original.content_sha256,
        )
    return tuple(result[key] for key in sorted(result))


def report_view(stored: StoredReport) -> ReportView:
    try:
        record, snapshot = stored.record, stored.snapshot
        identity, checkpoint = record.identity, snapshot.body.run.checkpoint
        plan = PlanBundle.model_validate_json(canonical_bytes(checkpoint.get("plan")))
        evidence = EvidenceBundle.model_validate_json(canonical_bytes(checkpoint.get("evidence")))
        review = ReviewDecision.model_validate_json(canonical_bytes(checkpoint.get("review")))
        if digest(evidence.model_dump(mode="json")) != review.evidence_sha256:
            raise ValueError("报告证据须与独立审核实际材料一致。")
        summary = ReviewResponse.model_validate(
            review.model_dump(include={"verdict", "summary", "findings"})
        )
        return ReportView(
            report_id=record.report_id,
            run_id=identity.run_id,
            symbol=identity.symbol,
            horizon=identity.horizon,
            as_of=identity.as_of,
            target_end=identity.target_end,
            created_at=record.created_at,
            plan=plan,
            evidence=evidence,
            review=summary,
            sources=_sources(snapshot, evidence),
        )
    except (ValidationError, ValueError, TypeError, KeyError) as error:
        raise CoreError(
            ErrorCode.REPLAY_MISMATCH,
            "报告业务内容与冻结快照不一致。",
            reason="report_view_invalid",
        ) from error
