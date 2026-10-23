"""锁内逐阶段调度；崩溃后只恢复未完成 attempt，不自动重发外部副作用。"""

import asyncio
from collections.abc import Mapping

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.run_lock import run_lock
from packages.core_v3.research.runner_types import StageContext, StageHandler
from packages.core_v3.research.state_machine import (
    NEXT_STAGE,
    ResearchRun,
    ResearchStage,
    ResearchState,
    ResearchStore,
    invalid_transition,
)

_ORDER = tuple(stage for stage in ResearchStage if stage is not ResearchStage.FAILED)


class ResearchRunner:
    def __init__(
        self, store: ResearchStore, handlers: Mapping[ResearchStage, StageHandler]
    ) -> None:
        self.store = store
        self.executions = ExecutionStore(store)
        self.handlers = dict(handlers)

    def _get_run(self, run_id: str) -> ResearchRun:
        run = self.store.get_run(run_id)
        if run is None:
            raise invalid_transition(run_id)
        return run

    async def run_until(self, run_id: str, through: ResearchStage) -> ResearchRun:
        if through is ResearchStage.FAILED:
            raise ValueError("FAILED 不是可执行的目标阶段。")
        with run_lock(self.store.db_path, run_id):
            return await self._advance(self._get_run(run_id), through)

    async def resume_failed(self, run_id: str, through: ResearchStage) -> ResearchRun:
        if through is ResearchStage.FAILED:
            raise ValueError("FAILED 不是可执行的目标阶段。")
        with run_lock(self.store.db_path, run_id):
            run = self._get_run(run_id)
            run = self.store.resume_failed(run_id, run.version)
            return await self._advance(run, through)

    async def _advance(self, run: ResearchRun, through: ResearchStage) -> ResearchRun:
        if run.state is ResearchState.IDLE:
            run = self.store.transition(
                run.run_id, ResearchStage.PREPARE, run.checkpoint, run.version
            )
        visited: set[ResearchStage] = set()
        while run.state is ResearchState.RUNNING and run.stage is not None:
            stage = run.stage
            if stage in visited or _ORDER.index(stage) > _ORDER.index(through):
                break
            handler = self.handlers.get(stage)
            if handler is None:
                break
            visited.add(stage)
            run = await self._execute(run, handler)
            if stage is through or (
                stage is ResearchStage.REVIEW and run.stage is ResearchStage.EVIDENCE
            ):
                break
        return run

    async def _execute(self, run: ResearchRun, handler: StageHandler) -> ResearchRun:
        attempt = self.executions.begin(run)
        context = StageContext(self.executions, run, attempt.attempt_id)
        try:
            result = await (
                handler.resume(context) if attempt.mode == "resume" else handler.execute(context)
            )
            next_stage = result.next_stage or NEXT_STAGE.get(run.stage)
            if next_stage is None:
                raise invalid_transition(run.run_id)
            if next_stage is ResearchStage.DONE:
                report_id = result.checkpoint.get("report_id")
                if not isinstance(report_id, str) or not report_id.strip():
                    raise CoreError(
                        ErrorCode.STAGE_TRANSITION_INVALID,
                        "发布阶段未提供有效报告 ID。",
                        run_id=run.run_id,
                        reason="report_not_ready",
                    )
            return self.executions.complete(
                attempt.attempt_id, next_stage, result.checkpoint, context.run.version
            )
        except asyncio.CancelledError:
            error = CoreError(ErrorCode.DSH_SESSION_CANCELLED, "研究任务已取消。")
            self._terminate_current(context, error, cancelled=True)
            raise
        except CoreError as error:
            self._terminate_current(context, error)
            raise
        except Exception as cause:
            error = CoreError(
                ErrorCode.STAGE_TRANSITION_INVALID,
                "阶段处理器执行失败。",
                run_id=run.run_id,
                stage=run.stage,
                reason="handler_error",
                exception_type=type(cause).__name__,
            )
            self._terminate_current(context, error)
            raise error from cause

    def _terminate_current(
        self, context: StageContext, error: CoreError, *, cancelled: bool = False
    ) -> None:
        current = self._get_run(context.run.run_id)
        if current.state is ResearchState.RUNNING and current.version == context.run.version:
            self.executions.terminate(
                context.attempt_id, error, context.run.version, cancelled=cancelled
            )
        elif current.state in (ResearchState.CANCELLED, ResearchState.FAILED):
            self.executions.close_terminal_attempt(context.attempt_id, current.version)

    async def run_research(self, request_id: str) -> str:
        run = await self.run_until(request_id, ResearchStage.DONE)
        report_id = run.checkpoint.get("report_id")
        if (
            run.state is not ResearchState.PUBLISHED
            or run.stage is not ResearchStage.DONE
            or not isinstance(report_id, str)
            or not report_id.strip()
        ):
            raise CoreError(
                ErrorCode.STAGE_TRANSITION_INVALID,
                "研究尚未发布有效报告。",
                run_id=request_id,
                stage=run.stage,
                reason="report_not_ready",
            )
        return report_id
