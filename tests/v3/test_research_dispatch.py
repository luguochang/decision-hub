"""提交到实际 runner 的纵向接线与正常停止排空，不调用网络或模型。"""

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api_v3.main import create_app
from apps.worker_v3.main import serve
from apps.worker_v3.research_scheduler import ResearchScheduler
from packages.core_v3.errors import CoreError
from packages.core_v3.research.request_queue import RequestStatus, RequestStore, ResearchRequest
from packages.core_v3.research.run_lock import run_lock
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.runner_types import StageContext, StageResult
from packages.core_v3.research.state_machine import ResearchStage, ResearchState, ResearchStore


async def collect_nothing(_: ResearchRequest) -> None:
    return None


class SyntheticStage:
    async def execute(self, context: StageContext) -> StageResult:
        return StageResult({**context.run.checkpoint, "synthetic_prepared": True})

    async def resume(self, context: StageContext) -> StageResult:
        return await self.execute(context)


async def test_post_worker_reopen_get_shows_actual_stage(db_path: Path) -> None:
    requests, runs = RequestStore(db_path), ResearchStore(db_path)
    request_id = str(uuid4())
    with TestClient(create_app(requests=requests, runs=runs)) as client:
        response = client.post(
            "/api/v3/research",
            json={"request_id": request_id, "symbol": "ETH-USDT-PERP", "horizon": "4h"},
        )
        assert response.status_code == 202 and response.json()["run"] is None
        scheduler = ResearchScheduler(
            requests,
            runs,
            prepare_inputs=collect_nothing,
            runner=ResearchRunner(runs, {ResearchStage.PREPARE: SyntheticStage()}),
        )
        result = await scheduler.run_once()
        assert result is not None and result.status is RequestStatus.WAITING
    with TestClient(create_app(db_path=db_path)) as reopened:
        progress = reopened.get(f"/api/v3/research/{request_id}").json()
        assert progress["status"] == "waiting" and progress["run"]["state"] == "running"
        assert progress["run"]["stage"] == "evidence"
        assert progress["error_reason"] == "stage_handler_missing"
        assert progress["report_id"] is None


async def test_normal_stop_drains_active_stage_without_cancelling_and_skips_next(
    db_path: Path,
) -> None:
    requests, runs = RequestStore(db_path), ResearchStore(db_path)
    first, second = str(uuid4()), str(uuid4())
    for request_id in (first, second):
        requests.enqueue(request_id, "BTC-USDT-PERP", "4h")
    started, release, stop = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class BlockingStage(SyntheticStage):
        async def execute(self, context: StageContext) -> StageResult:
            started.set()
            await release.wait()
            return await super().execute(context)

    scheduler = ResearchScheduler(
        requests,
        runs,
        prepare_inputs=collect_nothing,
        runner=ResearchRunner(runs, {ResearchStage.PREPARE: BlockingStage()}),
    )
    task = asyncio.create_task(serve(scheduler, stop))
    await asyncio.wait_for(started.wait(), timeout=2)
    stop.set()
    await asyncio.sleep(0)
    assert not task.done()
    release.set()
    await asyncio.wait_for(task, timeout=2)
    run = runs.get_run(first)
    assert run is not None and run.state is ResearchState.RUNNING
    assert run.stage is ResearchStage.EVIDENCE
    untouched = requests.get(second)
    assert untouched is not None and untouched.status is RequestStatus.QUEUED
    assert runs.get_run(second) is None


async def test_worker_lock_remains_held_during_external_collection(db_path: Path) -> None:
    requests, runs = RequestStore(db_path), ResearchStore(db_path)
    request_id = str(uuid4())
    requests.enqueue(request_id, "BTC-USDT-PERP", "4h")
    started, release = asyncio.Event(), asyncio.Event()

    async def collect(_: ResearchRequest) -> None:
        started.set()
        await release.wait()

    scheduler = ResearchScheduler(
        requests, runs, prepare_inputs=collect, runner=ResearchRunner(runs, {})
    )
    task = asyncio.create_task(scheduler.run_once())
    await asyncio.wait_for(started.wait(), timeout=2)
    try:
        with pytest.raises(CoreError) as caught:
            await ResearchScheduler(requests, runs).run_once()
        assert caught.value.context["reason"] == "run_locked"
    finally:
        release.set()
        await asyncio.wait_for(task, timeout=2)


async def test_existing_run_lock_waits_instead_of_claiming_research_failed(db_path: Path) -> None:
    requests, runs = RequestStore(db_path), ResearchStore(db_path)
    request_id = str(uuid4())
    requests.enqueue(request_id, "BTC-USDT-PERP", "4h")
    runs.create_run(request_id, "BTC-USDT-PERP", "4h", datetime.now(UTC))
    scheduler = ResearchScheduler(requests, runs, runner=ResearchRunner(runs, {}))
    with run_lock(db_path, request_id):
        result = await scheduler.run_once()
    assert result is not None and result.status is RequestStatus.WAITING
    assert result.error_reason == "run_busy" and result.error_code is None


async def test_collection_failure_logs_code_and_type_without_exception_credentials(
    db_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    requests, runs = RequestStore(db_path), ResearchStore(db_path)
    request_id = str(uuid4())
    requests.enqueue(request_id, "BTC-USDT-PERP", "4h")

    async def fail(_: ResearchRequest) -> None:
        raise ValueError("token=never-log-this")

    scheduler = ResearchScheduler(
        requests, runs, prepare_inputs=fail, runner=ResearchRunner(runs, {})
    )
    await scheduler.run_once()
    records = [
        record for record in caplog.records if record.name == "apps.worker_v3.research_scheduler"
    ]
    assert len(records) == 1
    assert records[0].__dict__["error_code"] == "stage_transition_invalid"
    assert records[0].__dict__["exception_type"] == "ValueError"
    assert records[0].__dict__["request_id"] == request_id
    assert "never-log-this" not in repr(records[0].__dict__)
