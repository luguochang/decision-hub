"""本地队列纵向调度；先收取输入再冻结时点，恢复仅接续已有研究。"""

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.request_queue import RequestStore, ResearchRequest
from packages.core_v3.research.run_lock import run_lock
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.state_machine import (
    ResearchRun,
    ResearchStage,
    ResearchState,
    ResearchStore,
)

type InputCollector = Callable[[ResearchRequest], Awaitable[None]]
WORKER_LOCK = "worker:research-requests"
_LOGGER = logging.getLogger(__name__)


class ResearchScheduler:
    def __init__(
        self,
        requests: RequestStore,
        runs: ResearchStore,
        *,
        runner: ResearchRunner | None = None,
        prepare_inputs: InputCollector | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if requests.db_path != runs.db_path or (runner and runner.store.db_path != runs.db_path):
            raise ValueError("队列、研究与 runner 必须使用同一独立数据库。")
        self.requests, self.runs = requests, runs
        self.runner, self.prepare_inputs, self.clock = runner, prepare_inputs, clock

    async def run_once(self, *, resume_waiting: bool = False) -> ResearchRequest | None:
        with run_lock(self.requests.db_path, WORKER_LOCK):
            request = self.requests.claim_next(include_waiting=resume_waiting)
            if request is None:
                return None
            return await self._dispatch(request)

    async def _dispatch(self, request: ResearchRequest) -> ResearchRequest:
        run = self.runs.get_run(request.request_id)
        if run is not None:
            if (run.symbol, run.horizon) != (request.symbol, request.horizon):
                return self.requests.settle(
                    request.request_id,
                    error_code=ErrorCode.STAGE_TRANSITION_INVALID,
                    error_reason="run_identity_mismatch",
                )
            if run.state in (
                ResearchState.PUBLISHED,
                ResearchState.FAILED,
                ResearchState.CANCELLED,
            ):
                return self._terminal(request, run)
        if self.runner is None or (run is None and self.prepare_inputs is None):
            return self.requests.mark_waiting(request.request_id, "runtime_not_configured")
        if run is None:
            try:
                assert self.prepare_inputs is not None
                await self.prepare_inputs(request)
                run = self.runs.create_run(
                    request.request_id, request.symbol, request.horizon, self.clock()
                )
            except Exception as error:
                return self._failure(request, error, "input_collection_failed")
        try:
            run = await self.runner.run_until(request.request_id, ResearchStage.DONE)
        except CoreError as error:
            if error.context.get("reason") == "run_locked":
                return self.requests.mark_waiting(request.request_id, "run_busy")
            return self._failure(request, error, "research_failed")
        if run.state in (ResearchState.PUBLISHED, ResearchState.FAILED, ResearchState.CANCELLED):
            return self._terminal(request, run)
        reason = (
            "stage_handler_missing" if run.stage not in self.runner.handlers else "stage_paused"
        )
        return self.requests.mark_waiting(request.request_id, reason)

    def _terminal(self, request: ResearchRequest, run: ResearchRun) -> ResearchRequest:
        reason = None if run.state is ResearchState.PUBLISHED else "research_" + run.state.value
        return self.requests.settle(
            request.request_id, error_code=run.error_code, error_reason=reason
        )

    def _failure(self, request: ResearchRequest, error: Exception, reason: str) -> ResearchRequest:
        code = error.code if isinstance(error, CoreError) else ErrorCode.STAGE_TRANSITION_INVALID
        _LOGGER.error(
            "研究调度未完成。",
            extra={
                "error_code": code.value,
                "exception_type": type(error).__name__,
                "request_id": request.request_id,
                "failure_reason": reason,
            },
        )
        return self.requests.settle(request.request_id, error_code=code, error_reason=reason)
