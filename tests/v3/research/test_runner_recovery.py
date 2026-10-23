"""通过重开真实库、取消与失败恢复证明不会重复 execute 外部副作用。"""

import asyncio
from datetime import datetime
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.runner_types import StageContext, StageResult
from packages.core_v3.research.state_machine import ResearchStage, ResearchState, ResearchStore


class IntentHandler:
    def __init__(self, *, fail: bool = False, wait: bool = False) -> None:
        self.calls: list[str] = []
        self.context: StageContext | None = None
        self.fail = fail
        self.wait = wait
        self.started = asyncio.Event()

    async def execute(self, context: StageContext) -> StageResult:
        self.calls.append("execute")
        self.context = context
        context.save_checkpoint({"request_id": "synthetic:intent", "accepted": False})
        self.started.set()
        if self.wait:
            await asyncio.Event().wait()
        if self.fail:
            raise CoreError(ErrorCode.DSH_SESSION_TIMEOUT, "合成请求受理未知。")
        return StageResult({**context.run.checkpoint, "complete": True})

    async def resume(self, context: StageContext) -> StageResult:
        self.calls.append("resume")
        self.context = context
        assert context.run.checkpoint["request_id"] == "synthetic:intent"
        return StageResult({**context.run.checkpoint, "reconciled": True})


@pytest.mark.asyncio
async def test_reopen_orphan_resumes_without_execute_and_completed_stage_is_not_repeated(
    db_path: Path, as_of: datetime
) -> None:
    store = ResearchStore(db_path)
    store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    run = store.transition("r1", ResearchStage.PREPARE, {}, 0)
    executions = ExecutionStore(store)
    attempt = executions.begin(run)
    saved = executions.save_checkpoint(
        attempt.attempt_id, {"request_id": "synthetic:intent"}, run.version
    )
    reopened = ResearchStore(db_path)
    handler = IntentHandler()
    runner = ResearchRunner(reopened, {ResearchStage.PREPARE: handler})
    resumed = await runner.run_until("r1", ResearchStage.PREPARE)
    assert resumed.stage is ResearchStage.EVIDENCE and resumed.checkpoint["reconciled"] is True
    assert handler.calls == ["resume"]
    assert executions.get_attempt(attempt.attempt_id).status == "superseded"
    with pytest.raises(CoreError):
        executions.save_checkpoint(attempt.attempt_id, {}, saved.version)
    assert await runner.run_until("r1", ResearchStage.PREPARE) == resumed
    assert handler.calls == ["resume"]


@pytest.mark.asyncio
async def test_failure_does_not_autoretry_and_requires_explicit_resume(
    research_store: ResearchStore, as_of: datetime
) -> None:
    research_store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    handler = IntentHandler(fail=True)
    runner = ResearchRunner(research_store, {ResearchStage.PREPARE: handler})
    with pytest.raises(CoreError) as caught:
        await runner.run_until("r1", ResearchStage.PREPARE)
    assert caught.value.code is ErrorCode.DSH_SESSION_TIMEOUT
    failed = research_store.get_run("r1")
    assert failed is not None and failed.state is ResearchState.FAILED
    assert failed.checkpoint == {"request_id": "synthetic:intent", "accepted": False}
    assert await runner.run_until("r1", ResearchStage.DONE) == failed
    assert handler.calls == ["execute"]
    resumed = await runner.resume_failed("r1", ResearchStage.PREPARE)
    assert resumed.stage is ResearchStage.EVIDENCE
    assert resumed.checkpoint["reconciled"] is True
    assert handler.calls == ["execute", "resume"]
    assert handler.context is not None
    with pytest.raises(CoreError):
        handler.context.save_checkpoint({"late": True})


@pytest.mark.asyncio
async def test_cancelled_async_task_preserves_checkpoint_and_cannot_resume(
    research_store: ResearchStore, as_of: datetime
) -> None:
    research_store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    handler = IntentHandler(wait=True)
    runner = ResearchRunner(research_store, {ResearchStage.PREPARE: handler})
    task = asyncio.create_task(runner.run_until("r1", ResearchStage.DONE))
    await handler.started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    run = research_store.get_run("r1")
    assert run is not None and run.state is ResearchState.CANCELLED
    assert run.checkpoint["request_id"] == "synthetic:intent"
    assert await runner.run_until("r1", ResearchStage.DONE) == run
    with pytest.raises(CoreError):
        await runner.resume_failed("r1", ResearchStage.DONE)
    assert handler.calls == ["execute"]


class ReviewBackHandler:
    async def execute(self, context: StageContext) -> StageResult:
        return StageResult({"review_rejected": True}, ResearchStage.EVIDENCE)

    async def resume(self, context: StageContext) -> StageResult:
        return await self.execute(context)


@pytest.mark.asyncio
async def test_review_return_is_explicit_and_stops_before_automatic_loop(
    research_store: ResearchStore, as_of: datetime
) -> None:
    run = research_store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    for stage in (
        ResearchStage.PREPARE,
        ResearchStage.EVIDENCE,
        ResearchStage.FORECAST,
        ResearchStage.PLAN,
        ResearchStage.REVIEW,
    ):
        run = research_store.transition("r1", stage, {}, run.version)
    evidence = IntentHandler()
    runner = ResearchRunner(
        research_store,
        {ResearchStage.REVIEW: ReviewBackHandler(), ResearchStage.EVIDENCE: evidence},
    )
    returned = await runner.run_until("r1", ResearchStage.DONE)
    assert returned.stage is ResearchStage.EVIDENCE
    assert returned.checkpoint == {"review_rejected": True}
    assert evidence.calls == []


class ExternalCancelHandler:
    def __init__(self, store: ResearchStore) -> None:
        self.store = store
        self.attempt_id: str | None = None

    async def execute(self, context: StageContext) -> StageResult:
        self.attempt_id = context.attempt_id
        context.save_checkpoint({"intent": "synthetic:external-cancel"})
        self.store.cancel(context.run.run_id, context.run.version)
        return StageResult({"must_not_publish": True})

    async def resume(self, context: StageContext) -> StageResult:
        raise AssertionError("取消研究不能恢复执行。")


@pytest.mark.asyncio
async def test_late_handler_result_cannot_overwrite_external_cancellation(
    research_store: ResearchStore, as_of: datetime
) -> None:
    research_store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    handler = ExternalCancelHandler(research_store)
    runner = ResearchRunner(research_store, {ResearchStage.PREPARE: handler})
    with pytest.raises(CoreError):
        await runner.run_until("r1", ResearchStage.DONE)
    run = research_store.get_run("r1")
    assert run is not None and run.state is ResearchState.CANCELLED
    assert run.checkpoint == {"intent": "synthetic:external-cancel"}
    assert handler.attempt_id is not None
    assert runner.executions.get_attempt(handler.attempt_id).status == "cancelled"
