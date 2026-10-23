"""候选、检查点和终态边界崩溃后复用同一文件，pending不可公开。"""

import sqlite3
from copy import deepcopy
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.reporting.report_models import PublicationIdentity
from packages.core_v3.reporting.snapshot_models import ResearchSnapshot
from packages.core_v3.reporting.storage import ReportStore, StoredReport
from packages.core_v3.research import execution_store as execution_module
from packages.core_v3.research import stage_publish as stage_module
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import (
    JsonValue,
    ResearchRun,
    ResearchStage,
    ResearchState,
)

from .test_model_turn_support import SimulatedCrash
from .test_publish_stage import publish_runner
from .test_publish_stage_support import PublicationHarness
from .test_publish_stage_support import plan_harness as plan_harness
from .test_publish_stage_support import publication_harness as publication_harness
from .test_publish_stage_support import review_harness as review_harness


def install_crash(point: str, monkeypatch: pytest.MonkeyPatch) -> None:
    original_put = ReportStore.put
    original_update = execution_module.update_run
    if point == "candidate":

        def stop_after_candidate(
            self: ReportStore,
            identity: PublicationIdentity,
            snapshot: ResearchSnapshot,
        ) -> StoredReport:
            original_put(self, identity, snapshot)
            raise SimulatedCrash

        monkeypatch.setattr(ReportStore, "put", stop_after_candidate)
    elif point == "checkpoint":

        def stop_before_terminal(*args: object, **kwargs: object) -> None:
            raise SimulatedCrash

        monkeypatch.setattr(ExecutionStore, "complete", stop_before_terminal)
    else:

        def stop_inside_transaction(
            connection: sqlite3.Connection,
            run: ResearchRun,
            state: ResearchState,
            stage: ResearchStage | None,
            checkpoint: str,
            error_code: ErrorCode | None = None,
        ) -> ResearchRun:
            result = original_update(connection, run, state, stage, checkpoint, error_code)
            if stage is ResearchStage.DONE:
                raise SimulatedCrash
            return result

        monkeypatch.setattr(execution_module, "update_run", stop_inside_transaction)


@pytest.mark.parametrize("point", ["candidate", "checkpoint", "terminal_transaction"])
async def test_restart_reuses_invisible_candidate_and_its_original_snapshot(
    publication_harness: PublicationHarness,
    monkeypatch: pytest.MonkeyPatch,
    point: str,
) -> None:
    value, env = publication_harness, publication_harness.review.forecast.env
    with monkeypatch.context() as interrupted:
        install_crash(point, interrupted)
        with pytest.raises(SimulatedCrash):
            await publish_runner(value).run_until("r1", ResearchStage.PUBLISH)
    stopped = env.runs.get_run("r1")
    assert stopped is not None and stopped.state is ResearchState.RUNNING
    candidate = value.reports.candidate_for_run("r1")
    assert candidate is not None and value.reports.get_published(candidate.record.report_id) is None
    path = value.directory / (candidate.record.snapshot_sha256 + ".json")
    before_bytes, before_time = path.read_bytes(), path.stat().st_mtime_ns
    before_calls = list(value.review.backend.calls)

    def do_not_rebuild(*args: object, **kwargs: object) -> None:
        raise AssertionError("恢复必须复用原文件和generated_at")

    monkeypatch.setattr(stage_module, "build_snapshot", do_not_rebuild)
    complete = await publish_runner(value).run_until("r1", ResearchStage.PUBLISH)
    assert complete.state is ResearchState.PUBLISHED and complete.stage is ResearchStage.DONE
    assert complete.checkpoint["report_id"] == candidate.record.report_id
    assert value.reports.get_published(candidate.record.report_id) == candidate
    assert path.read_bytes() == before_bytes and path.stat().st_mtime_ns == before_time
    assert (
        value.review.backend.calls == before_calls
        and len(list(value.directory.glob("*.json"))) == 1
    )


async def test_a_later_valid_log_suffix_does_not_change_original_publication_business(
    publication_harness: PublicationHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value, env = publication_harness, publication_harness.review.forecast.env
    with monkeypatch.context() as interrupted:
        install_crash("candidate", interrupted)
        with pytest.raises(SimulatedCrash):
            await publish_runner(value).run_until("r1", ResearchStage.PUBLISH)
    candidate = value.reports.candidate_for_run("r1")
    assert candidate is not None
    old = candidate.snapshot.body.session_logs[0]
    env.logs.append(
        old.session_id,
        [
            {
                "seq": old.entries[-1].event_seq + 10,
                "type": "synthetic/post-capture-metadata",
                "data": {"audit_only": True},
            }
        ],
    )
    complete = await publish_runner(value).run_until("r1", ResearchStage.PUBLISH)
    assert complete.state is ResearchState.PUBLISHED
    assert value.reports.get_published(candidate.record.report_id) == candidate


async def test_checkpoint_cas_failure_keeps_candidate_hidden_until_explicit_resume(
    publication_harness: PublicationHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value, env = publication_harness, publication_harness.review.forecast.env
    original = StageContext.save_checkpoint

    def reject_checkpoint(self: StageContext, checkpoint: dict[str, JsonValue]) -> object:
        if "report_id" in checkpoint:
            raise CoreError(ErrorCode.STAGE_TRANSITION_INVALID, "合成CAS失败")
        return original(self, checkpoint)

    monkeypatch.setattr(StageContext, "save_checkpoint", reject_checkpoint)
    with pytest.raises(CoreError):
        await publish_runner(value).run_until("r1", ResearchStage.PUBLISH)
    failed = env.runs.get_run("r1")
    assert failed is not None and failed.state is ResearchState.FAILED
    candidate = value.reports.candidate_for_run("r1")
    assert candidate is not None and value.reports.get_published(candidate.record.report_id) is None
    assert "report_id" not in failed.checkpoint
    monkeypatch.setattr(StageContext, "save_checkpoint", original)
    complete = await publish_runner(value).resume_failed("r1", ResearchStage.PUBLISH)
    assert complete.stage is ResearchStage.DONE
    assert value.reports.get_published(candidate.record.report_id) == candidate


async def test_existing_report_id_in_checkpoint_does_not_skip_current_proof_validation(
    publication_harness: PublicationHarness,
) -> None:
    value, env = publication_harness, publication_harness.review.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    checkpoint = deepcopy(run.checkpoint)
    checkpoint["report_id"] = "report-" + "f" * 64
    cast(dict[str, JsonValue], checkpoint["review"])["summary"] = "forged cached approval"
    env.runs.save_checkpoint("r1", checkpoint, run.version)
    with pytest.raises(CoreError):
        await publish_runner(value).run_until("r1", ResearchStage.PUBLISH)
    assert value.reports.candidate_for_run("r1") is None
    assert not list(value.directory.glob("*.json"))
