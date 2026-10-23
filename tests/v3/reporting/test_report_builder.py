"""报告摘要保留完整业务结论，避免将原始训练样本与审计日志送入首屏。"""

from dataclasses import replace
from datetime import timedelta

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.reporting.report_builder import ReportView, report_view
from packages.core_v3.research.state_machine import ResearchStage

from ..research.test_publish_stage import publish_runner
from ..research.test_publish_stage_completeness import changed_checkpoint, complete_draft
from ..research.test_publish_stage_support import PublicationHarness
from ..research.test_publish_stage_support import plan_harness as plan_harness
from ..research.test_publish_stage_support import publication_harness as publication_harness
from ..research.test_publish_stage_support import review_harness as review_harness


async def test_view_keeps_business_evidence_and_labels_without_raw_training_or_proofs(
    publication_harness: PublicationHarness,
) -> None:
    value = publication_harness
    run = await publish_runner(value).run_until("r1", ResearchStage.PUBLISH)
    report_id = run.checkpoint["report_id"]
    assert isinstance(report_id, str)
    stored = value.reports.get_published(report_id)
    assert stored is not None
    view = report_view(stored)
    assert view.report_id == report_id and view.run_id == "r1"
    assert view.symbol == "BTC-USDT-PERP" and view.horizon == "4h"
    assert view.as_of == run.as_of and view.target_end == view.plan.target_end
    assert view.review.verdict == "approve" and view.review.summary == "合成独立审核通过"
    assert len(view.evidence.items) == 4 and view.plan.reference_price == "123.4500"
    assert view.plan.forecast.probabilities == {"up": 0.5, "down": 0.25, "neutral": 0.25}
    assert view.plan.forecast.calibrated is False
    assert view.plan.costs.policy.label == "PAPER成本政策，非账户实测费率"
    text = view.model_dump_json()
    for hidden in (
        "samples",
        "candles",
        "session_logs",
        "original_response",
        "pc_readable",
        "qualified",
    ):
        assert '"' + hidden + '"' not in text
    assert ReportView.model_validate_json(text) == view
    assert len(view.sources) == 3
    for source in view.sources:
        original = next(
            item
            for item in stored.snapshot.body.artifacts
            if item.observation_id == source.observation_id
        )
        assert (source.source_id, source.source_uri, source.known_at, source.content_sha256) == (
            original.source_id,
            original.source_uri,
            original.known_at,
            original.content_sha256,
        )
        assert source.known_at < view.as_of and source.source_uri.startswith("feature-store://")


async def test_same_identity_evidence_is_bound_to_actual_review_materials(
    publication_harness: PublicationHarness,
) -> None:
    value = publication_harness
    verified, snapshot = await complete_draft(value)
    stored = value.reports.put(verified.identity, changed_checkpoint(snapshot, "evidence"))
    with pytest.raises(CoreError) as caught:
        report_view(stored)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH


@pytest.mark.parametrize("damage", ["missing", "source", "known_at"])
async def test_source_projection_rejects_missing_or_mismatched_evidence_metadata(
    publication_harness: PublicationHarness,
    damage: str,
) -> None:
    value = publication_harness
    verified, snapshot = await complete_draft(value)
    stored = value.reports.put(verified.identity, snapshot)
    identity = verified.inputs.parents.inputs.evidence.items[0].artifact_observation_id
    selected = next(item for item in snapshot.body.artifacts if item.observation_id == identity)
    remaining = [item for item in snapshot.body.artifacts if item.observation_id != identity]
    if damage != "missing":
        changed = (
            {"source_id": "foreign"}
            if damage == "source"
            else {"known_at": selected.known_at - timedelta(seconds=1)}
        )
        remaining.append(selected.model_copy(update=changed))
    altered = snapshot.model_copy(
        update={"body": snapshot.body.model_copy(update={"artifacts": tuple(remaining)})}
    )
    with pytest.raises(CoreError) as caught:
        report_view(replace(stored, snapshot=altered))
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH
