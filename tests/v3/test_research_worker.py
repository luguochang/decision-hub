"""真实库与真实 runner 的离线调度；所有阶段处理器均为明确合成样本。"""

import asyncio
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from apps.worker_v3.research_scheduler import ResearchScheduler
from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.request_queue import RequestStatus, RequestStore, ResearchRequest
from packages.core_v3.research.run_lock import run_lock
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.runner_types import StageContext, StageResult
from packages.core_v3.research.state_machine import ResearchStage, ResearchState, ResearchStore


class SyntheticPrepare:
    def __init__(self, calls: list[str], *, crash: bool = False, fail: bool = False) -> None:
        self.calls, self.crash, self.fail = calls, crash, fail

    async def execute(self, context: StageContext) -> StageResult:
        self.calls.append("execute")
        context.save_checkpoint({"synthetic_saved": True})
        if self.crash:
            raise SystemExit("synthetic process exit")
        if self.fail:
            raise CoreError(ErrorCode.FEATURE_NOT_FOUND, "合成输入不足。")
        return StageResult(context.run.checkpoint)

    async def resume(self, context: StageContext) -> StageResult:
        self.calls.append("resume")
        assert context.run.checkpoint["synthetic_saved"] is True
        return StageResult(context.run.checkpoint)


def enqueue(requests: RequestStore) -> str:
    request_id = str(uuid4())
    requests.enqueue(request_id, "BTC-USDT-PERP", "4h")
    return request_id


async def no_collection(_: ResearchRequest) -> None:
    return None


async def test_precollect_commits_before_asof_and_waits_for_missing_handler(db_path: Path) -> None:
    requests, runs = RequestStore(db_path), ResearchStore(db_path)
    request_id = enqueue(requests)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    calls: list[str] = []

    async def collect(request: ResearchRequest) -> None:
        nonlocal now
        assert request.request_id == request_id
        assert runs.get_run(request_id) is None
        with closing(sqlite3.connect(db_path, timeout=0)) as db, db:
            db.execute("CREATE TABLE synthetic_collection (value TEXT)")
            db.execute("INSERT INTO synthetic_collection VALUES ('collected')")
        now += timedelta(minutes=1)
        calls.append("collect")

    scheduler = ResearchScheduler(
        requests,
        runs,
        prepare_inputs=collect,
        clock=lambda: now,
        runner=ResearchRunner(runs, {ResearchStage.PREPARE: SyntheticPrepare(calls)}),
    )
    result = await scheduler.run_once()
    assert result is not None and result.status is RequestStatus.WAITING
    assert result.error_reason == "stage_handler_missing"
    run = runs.get_run(request_id)
    assert run is not None and run.as_of == now
    assert run.state is ResearchState.RUNNING and run.stage is ResearchStage.EVIDENCE
    assert "report_id" not in run.checkpoint
    assert calls == ["collect", "execute"]
    assert await scheduler.run_once() is None
    await scheduler.run_once(resume_waiting=True)
    assert calls == ["collect", "execute"]


async def test_default_runtime_is_explicit_waiting_without_creating_run(db_path: Path) -> None:
    requests, runs = RequestStore(db_path), ResearchStore(db_path)
    request_id = enqueue(requests)
    result = await ResearchScheduler(requests, runs).run_once()
    assert result is not None and result.status is RequestStatus.WAITING
    assert result.error_reason == "runtime_not_configured"
    assert runs.get_run(request_id) is None


async def test_crash_recovers_same_run_and_attempt_without_recollection(db_path: Path) -> None:
    requests, runs = RequestStore(db_path), ResearchStore(db_path)
    request_id = enqueue(requests)
    calls: list[str] = []
    scheduler = ResearchScheduler(
        requests,
        runs,
        prepare_inputs=no_collection,
        runner=ResearchRunner(runs, {ResearchStage.PREPARE: SyntheticPrepare(calls, crash=True)}),
    )
    with pytest.raises(SystemExit):
        await scheduler.run_once()
    first = runs.get_run(request_id)
    assert first is not None and first.state is ResearchState.RUNNING
    active = requests.get(request_id)
    assert active is not None and active.status is RequestStatus.ACTIVE

    async def forbidden(_: ResearchRequest) -> None:
        raise AssertionError("恢复不能重新收取或冻结输入")

    reopened = ResearchStore(db_path)
    recovered = ResearchScheduler(
        RequestStore(db_path),
        reopened,
        prepare_inputs=forbidden,
        runner=ResearchRunner(reopened, {ResearchStage.PREPARE: SyntheticPrepare(calls)}),
    )
    result = await recovered.run_once()
    assert result is not None and result.status is RequestStatus.WAITING
    current = reopened.get_run(request_id)
    assert current is not None and current.as_of == first.as_of
    assert current.stage is ResearchStage.EVIDENCE
    assert calls == ["execute", "resume"]


async def test_handler_failure_is_terminal_without_automatic_retry(db_path: Path) -> None:
    requests, runs = RequestStore(db_path), ResearchStore(db_path)
    request_id = enqueue(requests)
    calls: list[str] = []
    scheduler = ResearchScheduler(
        requests,
        runs,
        prepare_inputs=no_collection,
        runner=ResearchRunner(runs, {ResearchStage.PREPARE: SyntheticPrepare(calls, fail=True)}),
    )
    result = await scheduler.run_once()
    assert result is not None and result.status is RequestStatus.SETTLED
    assert result.error_code is ErrorCode.FEATURE_NOT_FOUND
    run = runs.get_run(request_id)
    assert run is not None and run.state is ResearchState.FAILED
    assert await scheduler.run_once(resume_waiting=True) is None
    assert calls == ["execute"]


async def test_precollection_error_persists_safe_failure_without_model(db_path: Path) -> None:
    requests, runs = RequestStore(db_path), ResearchStore(db_path)
    request_id = enqueue(requests)

    async def failed(_: ResearchRequest) -> None:
        raise ValueError("secret-token-should-not-persist")

    scheduler = ResearchScheduler(
        requests, runs, prepare_inputs=failed, runner=ResearchRunner(runs, {})
    )
    result = await scheduler.run_once()
    assert result is not None and result.status is RequestStatus.SETTLED
    assert result.error_code is ErrorCode.STAGE_TRANSITION_INVALID
    assert result.error_reason == "input_collection_failed"
    assert runs.get_run(request_id) is None
    assert "secret" not in repr(result)
    assert await scheduler.run_once() is None


async def test_global_os_lock_covers_external_work_and_crash_releases_it(db_path: Path) -> None:
    requests, runs = RequestStore(db_path), ResearchStore(db_path)
    enqueue(requests)
    scheduler = ResearchScheduler(requests, runs)
    with run_lock(db_path, "worker:research-requests"):
        with pytest.raises(CoreError) as caught:
            await scheduler.run_once()
        assert caught.value.context["reason"] == "run_locked"
    assert await scheduler.run_once() is not None


async def test_existing_cancelled_run_is_settled_without_reexecution(db_path: Path) -> None:
    requests, runs = RequestStore(db_path), ResearchStore(db_path)
    request_id = enqueue(requests)
    run = runs.create_run(request_id, "BTC-USDT-PERP", "4h", datetime.now(UTC))
    runs.cancel(request_id, run.version)
    result = await ResearchScheduler(requests, runs).run_once()
    assert result is not None and result.status is RequestStatus.SETTLED
    assert result.error_code is ErrorCode.DSH_SESSION_CANCELLED
    assert await ResearchScheduler(requests, runs).run_once(resume_waiting=True) is None


async def test_process_stop_during_collection_leaves_resumable_active(db_path: Path) -> None:
    requests, runs = RequestStore(db_path), ResearchStore(db_path)
    request_id = enqueue(requests)

    async def stopped(_: ResearchRequest) -> None:
        raise asyncio.CancelledError

    scheduler = ResearchScheduler(
        requests, runs, prepare_inputs=stopped, runner=ResearchRunner(runs, {})
    )
    with pytest.raises(asyncio.CancelledError):
        await scheduler.run_once()
    result = requests.get(request_id)
    assert result is not None and result.status is RequestStatus.ACTIVE
    assert runs.get_run(request_id) is None
