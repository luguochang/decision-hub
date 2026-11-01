"""Authenticated positioning reads never collect data or start a model."""

import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from packages.kernel.decision_hub_kernel.application.positioning_runtime import (
    PositioningRuntimeStore,
)


def positioning_overview_router(
    *,
    owner: Callable[..., str],
    data_root: Path | None = None,
    now: Callable[[], datetime] | None = None,
) -> APIRouter:
    root = data_root or Path(
        os.getenv("DECISION_HUB_POSITIONING_ROOT", "D:/DH-positioning-runtime")
    )
    store = PositioningRuntimeStore(root)
    clock = now or (lambda: datetime.now(UTC))
    router = APIRouter()

    @router.get("/research/positioning", response_model=None)
    async def read(
        request: Request, response: Response, as_of: datetime | None = None
    ) -> dict[str, Any]:
        identity = owner(request, response, False)
        current = clock()
        cutoff = as_of or current
        if cutoff.utcoffset() is None or cutoff > current:
            raise HTTPException(422, "positioning_query_cutoff_invalid")
        response.headers["Cache-Control"] = "no-store"
        try:
            return await run_in_threadpool(store.overview, identity, as_of=cutoff)
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise HTTPException(502, "positioning_snapshot_invalid") from error

    return router
