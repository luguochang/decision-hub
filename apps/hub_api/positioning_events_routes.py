"""Owner-only frozen event material. GET never acquires or persists anything."""

import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from packages.kernel.decision_hub_kernel.application.positioning_event_cards import (
    read_event_dashboard,
    timestamp,
)
from packages.kernel.decision_hub_kernel.application.positioning_event_context import (
    attach_event_market_context,
)
from packages.kernel.decision_hub_kernel.application.positioning_runtime import (
    PositioningRuntimeStore,
)


def positioning_events_router(
    *,
    owner: Callable[..., str],
    material_path: Path | None = None,
    now: Callable[[], datetime] | None = None,
    positioning_root: Path | None = None,
) -> APIRouter:
    router = APIRouter()
    clock = now or (lambda: datetime.now(UTC))
    store = PositioningRuntimeStore(
        positioning_root
        or Path(os.getenv("DECISION_HUB_POSITIONING_ROOT", "D:/DH-positioning-runtime"))
    )

    def dashboard(cutoff: datetime) -> dict[str, Any]:
        return attach_event_market_context(
            read_event_dashboard(cutoff, material_path), store, as_of=cutoff
        )

    @router.get("/research/positioning-events", response_model=None)
    async def read(
        request: Request,
        response: Response,
        as_of: datetime | None = None,
    ) -> dict[str, Any]:
        owner(request, response, False)
        response.headers["Cache-Control"] = "no-store"
        try:
            cutoff = timestamp(as_of or clock())
            if cutoff > timestamp(clock()):
                raise HTTPException(422, "event_as_of_future")
            return await run_in_threadpool(dashboard, cutoff)
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            if "timezone" in str(error):
                raise HTTPException(422, "event_timezone_required") from None
            raise HTTPException(409, "event_frozen_material_invalid") from None
        except OSError:
            raise HTTPException(409, "event_frozen_material_unavailable") from None

    return router
