"""提交与查询展示实际调度状态，只提供已持久化且可读的报告ID。"""

from collections.abc import Callable
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict

from apps.api_v3.report_routes import report_error
from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.request_queue import RequestStatus, RequestStore, ResearchRequest
from packages.core_v3.research.state_machine import (
    ResearchRun,
    ResearchStage,
    ResearchState,
    ResearchStore,
)


class ResearchSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Literal["4h", "24h", "72h"]


class RunProgress(BaseModel):
    run_id: str
    state: ResearchState
    stage: ResearchStage | None
    last_active_stage: ResearchStage | None
    as_of: datetime
    updated_at: datetime
    error_code: str | None


class RequestProgress(BaseModel):
    request_id: str
    symbol: str
    horizon: str
    status: RequestStatus
    created_at: datetime
    updated_at: datetime
    error_code: str | None
    error_reason: str | None
    run: RunProgress | None
    report_id: str | None = None


def _report_id(
    request: ResearchRequest, run: ResearchRun | None, reports: ReportStore | None
) -> str | None:
    if (
        run is None
        or reports is None
        or (run.state is not ResearchState.PUBLISHED or run.stage is not ResearchStage.DONE)
    ):
        return None
    candidate = run.checkpoint.get("report_id")
    stored = reports.get_published(candidate) if isinstance(candidate, str) else None
    if stored is None:
        return None
    identity = stored.record.identity
    if (request.request_id, request.symbol, request.horizon) != (
        run.run_id,
        run.symbol,
        run.horizon,
    ) or (identity.run_id, identity.symbol, identity.horizon, identity.as_of) != (
        run.run_id,
        run.symbol,
        run.horizon,
        run.as_of,
    ):
        raise CoreError(ErrorCode.STAGE_TRANSITION_INVALID, "报告与当前研究请求不一致。")
    return stored.record.report_id


def progress(
    request: ResearchRequest, run: ResearchRun | None, reports: ReportStore | None = None
) -> RequestProgress:
    current = (
        None
        if run is None
        else RunProgress(
            run_id=run.run_id,
            state=run.state,
            stage=run.stage,
            last_active_stage=run.last_active_stage,
            as_of=run.as_of,
            updated_at=run.updated_at,
            error_code=run.error_code,
        )
    )
    return RequestProgress(
        request_id=request.request_id,
        symbol=request.symbol,
        horizon=request.horizon,
        status=request.status,
        created_at=request.created_at,
        updated_at=request.updated_at,
        error_code=request.error_code,
        error_reason=request.error_reason,
        run=current,
        report_id=_report_id(request, run, reports),
    )


def research_router(
    stores: Callable[[], tuple[RequestStore, ResearchStore]],
    reports: Callable[[], ReportStore],
) -> APIRouter:
    router = APIRouter(prefix="/api/v3/research", tags=["research"])

    def submit(body: ResearchSubmission, response: Response) -> RequestProgress:
        requests, runs = stores()
        try:
            request, created = requests.enqueue(str(body.request_id), body.symbol, body.horizon)
        except CoreError as error:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": error.code.value,
                    "reason": "request_conflict",
                    "message": "此请求 ID 已用于另一组研究参数。",
                },
            ) from error
        response.status_code = 202 if created else 200
        return response_progress(request, runs)

    def get(request_id: UUID) -> RequestProgress:
        requests, runs = stores()
        request = requests.get(str(request_id))
        if request is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "code": "feature_not_found",
                    "reason": "request_not_found",
                    "message": "未找到此研究请求。",
                },
            )
        return response_progress(request, runs)

    def response_progress(request: ResearchRequest, runs: ResearchStore) -> RequestProgress:
        run = runs.get_run(request.request_id)
        has_report = run is not None and (
            run.state is ResearchState.PUBLISHED
            and run.stage is ResearchStage.DONE
            and isinstance(run.checkpoint.get("report_id"), str)
        )
        try:
            return progress(request, run, reports() if has_report else None)
        except CoreError as error:
            raise report_error(error) from error

    router.add_api_route(
        "", submit, methods=["POST"], response_model=RequestProgress, status_code=202
    )
    router.add_api_route("/{request_id}", get, methods=["GET"], response_model=RequestProgress)
    return router
