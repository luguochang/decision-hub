"""Owner-only analysis reads using the existing settings session authority."""

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from packages.kernel.decision_hub_kernel.application.perpetual_analysis import (
    PerpetualAnalysisQuery,
)


def perpetual_analysis_router(
    query: PerpetualAnalysisQuery, *, owner: Callable[..., Any]
) -> APIRouter:
    router = APIRouter()

    @router.get("/research/analysis/{run_id}", response_model=None)
    async def read(run_id: str, request: Request, response: Response) -> dict[str, Any]:
        identity = owner(request, response, False)
        response.headers["Cache-Control"] = "no-store"
        try:
            return await run_in_threadpool(query.read, identity, run_id)
        except PermissionError as exc:
            raise HTTPException(403, "perpetual_analysis_owner_mismatch") from exc
        except LookupError as exc:
            raise HTTPException(404, "perpetual_analysis_admission_missing") from exc
        except (ValueError, TypeError, OSError) as exc:
            raise HTTPException(409, "perpetual_analysis_original_unavailable") from exc

    return router
