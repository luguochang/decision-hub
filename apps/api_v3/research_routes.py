"""提交与查询只暴露实际调度/研究进度，报告存储接通前不返回报告 ID。"""

from collections.abc import Callable
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict

from packages.core_v3.errors import CoreError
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
    horizon: Literal["4h"]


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
    report_id: None = None


def progress(request: ResearchRequest, run: ResearchRun | None) -> RequestProgress:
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
    )


def research_router(stores: Callable[[], tuple[RequestStore, ResearchStore]]) -> APIRouter:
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
        return progress(request, runs.get_run(request.request_id))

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
        return progress(request, runs.get_run(request.request_id))

    router.add_api_route(
        "", submit, methods=["POST"], response_model=RequestProgress, status_code=202
    )
    router.add_api_route("/{request_id}", get, methods=["GET"], response_model=RequestProgress)
    return router
