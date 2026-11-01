"""Owner-only macro dashboard. No collection or research on this route."""

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from packages.kernel.decision_hub_kernel.application.macro_liquidity import (
    macro_liquidity_dashboard,
)
from packages.provider_adapters.macro_market.macro_history import (
    DEFAULT_DATA_ROOT,
    read_macro_history,
)


def macro_liquidity_router(
    *, owner: Callable[..., str], data_root: Path = DEFAULT_DATA_ROOT,
    now: Callable[[], datetime] | None = None,
) -> APIRouter:
    router = APIRouter()
    clock = now or (lambda: datetime.now(UTC))

    def dashboard(as_of: datetime, identity: str) -> dict[str, Any]:
        history, gaps = read_macro_history(data_root)
        return macro_liquidity_dashboard(history, as_of) | dict(owner_id=identity, gaps=gaps)

    @router.get("/research/macro-liquidity", response_model=None)
    async def read(
        request: Request, response: Response, as_of: datetime | None = None,
    ) -> dict[str, Any]:
        identity = owner(request, response, False)
        cutoff = as_of or clock()
        if cutoff.tzinfo is None or cutoff.utcoffset() is None:
            raise HTTPException(422, "macro_query_timezone_required")
        response.headers["Cache-Control"] = "no-store"
        return await run_in_threadpool(dashboard, cutoff, identity)

    return router
