"""离线渲染只核冻结快照，不打开存储或把捕获状态改成终态。"""

import hashlib
from dataclasses import dataclass
from decimal import DecimalException

from pydantic import BaseModel, ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.reporting.report_models import PublicationIdentity, ReportRecord
from packages.core_v3.reporting.snapshot_models import ResearchSnapshot, canonical_bytes
from packages.core_v3.reporting.storage import StoredReport
from packages.core_v3.research.evidence_models import EvidenceBundle
from packages.core_v3.research.review_models import ReviewDecision
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchState


@dataclass(frozen=True)
class OfflineReport:
    snapshot: ResearchSnapshot
    plan: PlanBundle
    evidence: EvidenceBundle
    review: ReviewDecision
    identity: PublicationIdentity


def mismatch() -> CoreError:
    return CoreError(
        ErrorCode.REPLAY_MISMATCH,
        "报告快照、方案及审核原件未通过离线核验。",
        reason="html_report_invalid",
    )


def _model[T: BaseModel](model: type[T], raw: JsonValue) -> T:
    encoded = canonical_bytes(raw)
    parsed = model.model_validate_json(encoded)
    parsed = model.model_validate(parsed.model_dump(mode="python", warnings="error"))
    if encoded != canonical_bytes(parsed.model_dump(mode="json")):
        raise ValueError("业务原件缺失显式字段或规范值不一致。")
    return parsed


def _evidence_originals(value: OfflineReport) -> None:
    originals = {item.observation_id: item for item in value.snapshot.body.artifacts}
    for item in value.evidence.items:
        original = originals.get(item.artifact_observation_id)
        if original is None or (original.source_id, original.known_at) != (
            item.source_id,
            item.known_at,
        ):
            raise ValueError("证据实际来源观察不在快照内。")
        if item.quote not in original.content_bytes().decode("utf-8"):
            raise ValueError("证据引文不能从快照原件逐字核对。")


def _business(snapshot: ResearchSnapshot) -> OfflineReport:
    run = snapshot.body.run
    checkpoint = run.checkpoint
    plan = _model(PlanBundle, checkpoint.get("plan"))
    evidence = _model(EvidenceBundle, checkpoint.get("evidence"))
    review = _model(ReviewDecision, checkpoint.get("review"))
    materials = review.input_manifest.get("materials")
    if (
        review.verdict != "approve"
        or (plan.run_id, plan.symbol, plan.horizon, plan.as_of)
        != (run.run_id, run.symbol, run.horizon, run.as_of)
        or review.plan_sha256 != digest(plan.model_dump(mode="json"))
        or review.evidence_sha256 != digest(evidence.model_dump(mode="json"))
        or not isinstance(materials, dict)
        or canonical_bytes(materials.get("plan")) != canonical_bytes(checkpoint["plan"])
        or canonical_bytes(materials.get("evidence")) != canonical_bytes(checkpoint["evidence"])
    ):
        raise ValueError("报告须保留同一研究实际批准后的发布捕获状态。")
    identity = PublicationIdentity(
        run_id=run.run_id,
        symbol=run.symbol,
        horizon=run.horizon,
        as_of=run.as_of,
        target_end=plan.target_end,
        review_attempt_id=review.attempt_id,
        review_input_sha256=review.input_sha256,
        plan_sha256=review.plan_sha256,
        review_sha256=digest(review.model_dump(mode="json")),
    )
    publishing = run.state is ResearchState.RUNNING and run.stage is ResearchStage.PUBLISH
    terminal = (
        run.state is ResearchState.PUBLISHED
        and run.stage is ResearchStage.DONE
        and checkpoint.get("report_id") == identity.report_id
    )
    if not (publishing or terminal):
        raise ValueError("快照捕获状态或终态报告身份不一致。")
    result = OfflineReport(snapshot, plan, evidence, review, identity)
    _evidence_originals(result)
    return result


def verify_snapshot(snapshot: ResearchSnapshot) -> OfflineReport:
    try:
        raw = snapshot.model_dump(mode="python", warnings="error")
        checked = ResearchSnapshot.model_validate(raw)
        return _business(checked)
    except (ValidationError, ValueError, TypeError, KeyError, DecimalException) as error:
        raise mismatch() from error


def verify_report(stored: StoredReport) -> OfflineReport:
    value = verify_snapshot(stored.snapshot)
    try:
        record = ReportRecord.model_validate(
            stored.record.model_dump(mode="python", warnings="error")
        )
        raw = canonical_bytes(value.snapshot.model_dump(mode="json"))
        if (
            value.snapshot.body.run.state is not ResearchState.RUNNING
            or value.snapshot.body.run.stage is not ResearchStage.PUBLISH
            or record.identity != value.identity
            or record.snapshot_sha256 != value.snapshot.body_sha256
            or record.created_at != value.snapshot.body.generated_at
            or record.file_sha256 != hashlib.sha256(raw).hexdigest()
            or record.byte_length != len(raw)
        ):
            raise ValueError("报告索引与离线原件不一致。")
        return value
    except (ValidationError, ValueError, TypeError) as error:
        raise mismatch() from error
