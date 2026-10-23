"""发布前任何缺失或不匹配输入都不能生成可见报告。"""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.reporting.storage import ReportStore, StoredReport
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.stage_publish import PublishStage
from packages.core_v3.research.state_machine import ResearchStage

from .test_publish_stage import publish_runner
from .test_publish_stage_support import PublicationHarness
from .test_publish_stage_support import plan_harness as plan_harness
from .test_publish_stage_support import publication_harness as publication_harness
from .test_publish_stage_support import review_harness as review_harness


def stage(value: PublicationHarness, reports: ReportStore | None = None) -> PublishStage:
    env = value.review.forecast.env
    return PublishStage(
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        value.reports if reports is None else reports,
        workspace_path=value.review.workspace,
    )


async def test_missing_audit_logs_cannot_be_replaced_by_not_supplied_snapshot(
    publication_harness: PublicationHarness,
) -> None:
    value, env = publication_harness, publication_harness.review.forecast.env
    runner = ResearchRunner(env.runs, {ResearchStage.PUBLISH: stage(value)})
    with pytest.raises(CoreError) as caught:
        await runner.run_until("r1", ResearchStage.PUBLISH)
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND
    assert value.reports.candidate_for_run("r1") is None and not list(
        value.directory.glob("*.json")
    )


async def test_mismatched_report_database_is_rejected_before_writing_files(
    publication_harness: PublicationHarness,
    tmp_path: Path,
) -> None:
    value, env = publication_harness, publication_harness.review.forecast.env
    other = ReportStore(tmp_path / "other.db", tmp_path / "other-reports")
    runner = ResearchRunner(env.runs, {ResearchStage.PUBLISH: stage(value, other)})
    with pytest.raises(CoreError) as caught:
        await runner.run_until("r1", ResearchStage.PUBLISH)
    assert caught.value.context["reason"] == "publish_store_mismatch"
    assert other.candidate_for_run("r1") is None


async def test_completed_publish_attempt_cannot_generate_a_report_after_its_authority_ends(
    publication_harness: PublicationHarness,
) -> None:
    value, env = publication_harness, publication_harness.review.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    owner = env.executions.begin(run)
    context = StageContext(env.executions, run, owner.attempt_id)
    env.executions.complete(owner.attempt_id, ResearchStage.DONE, run.checkpoint, run.version)
    with pytest.raises(CoreError) as caught:
        await stage(value).execute(context)
    assert caught.value.context["reason"] == "publish_attempt_invalid"
    assert value.reports.candidate_for_run("r1") is None


@pytest.mark.parametrize("key", ["review", "plan", "base_rate_inputs", "plan_cost_inputs"])
async def test_bad_current_material_never_creates_a_candidate_or_terminal_success(
    publication_harness: PublicationHarness,
    key: str,
) -> None:
    value, env = publication_harness, publication_harness.review.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    checkpoint = deepcopy(run.checkpoint)
    checkpoint[key] = {"forged": "a cached approval cannot prove its source"}
    env.runs.save_checkpoint("r1", checkpoint, run.version)
    before = list(value.review.backend.calls)
    with pytest.raises(CoreError):
        await publish_runner(value).run_until("r1", ResearchStage.PUBLISH)
    assert value.reports.candidate_for_run("r1") is None
    assert value.review.backend.calls == before and not list(value.directory.glob("*.json"))


async def test_a_candidate_for_other_business_is_rejected_and_cannot_change_report_id(
    publication_harness: PublicationHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value, env = publication_harness, publication_harness.review.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    owner = env.executions.begin(run)
    context = StageContext(env.executions, run, owner.attempt_id)
    await publish_runner(value).handlers[ResearchStage.PUBLISH].execute(context)
    stored = value.reports.candidate_for_run("r1")
    assert stored is not None
    context.save_checkpoint(
        {key: value for key, value in context.run.checkpoint.items() if key != "report_id"}
    )
    foreign = replace(
        stored,
        record=stored.record.model_copy(
            update={
                "identity": stored.record.identity.model_copy(update={"review_sha256": "0" * 64}),
            }
        ),
    )

    def stale_candidate(self: ReportStore, run_id: str) -> StoredReport:
        return foreign

    monkeypatch.setattr(ReportStore, "candidate_for_run", stale_candidate)
    with pytest.raises(CoreError) as caught:
        await publish_runner(value).run_until("r1", ResearchStage.PUBLISH)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH
    failed = env.runs.get_run("r1")
    assert failed is not None and "report_id" not in failed.checkpoint
