"""充分性本地失败发生在付费模型之前，采集失败不造研究或重试。"""

from datetime import timedelta
from pathlib import Path
from typing import cast
from uuid import uuid4

import httpx

from apps.worker_v3.runtime import open_runtime
from apps.worker_v3.runtime_config import RuntimeConfig
from packages.core_v3.errors import ErrorCode
from packages.core_v3.research.state_machine import ResearchStage, ResearchState

from .test_market_runtime_support import RuntimeBackend, TickClock
from .test_public_inputs_support import NOW, SYMBOL, PublicBackend, milliseconds


class RareCurrentRegime(PublicBackend):
    def candles(self, request: httpx.Request) -> httpx.Response:
        response = super().candles(request)
        if request.url.params["bar"] != "1H":
            return response
        payload = cast(dict[str, list[list[str]]], response.json())
        for raw in payload["data"]:
            if int(raw[0]) >= int(milliseconds(NOW - timedelta(days=2))):
                raw[2] = "111"
                raw[4] = "110" if (int(raw[0]) // 3600000) % 2 else "100"
        return httpx.Response(200, json=payload)


async def test_mature_coverage_with_too_few_matching_regimes_never_charges(db_path: Path) -> None:
    public, native = RareCurrentRegime(), RuntimeBackend()
    config = RuntimeConfig(db_path, launch_url="http://localhost:4848/?token=synthetic")
    async with open_runtime(
        config, transport_factory=public.transport, connection=native, clock=TickClock()
    ) as scheduler:
        request_id = str(uuid4())
        scheduler.requests.enqueue(request_id, SYMBOL, "4h")
        result = await scheduler.run_once()
        assert result is not None and result.error_code is ErrorCode.BASE_RATE_INSUFFICIENT
        run = scheduler.runs.get_run(request_id)
        assert run is not None and run.state is ResearchState.FAILED
        assert run.last_active_stage is ResearchStage.PREPARE
        assert "base_rate_inputs" in run.checkpoint
        assert not native.calls and not native.prompts


async def test_actual_transport_failure_is_recorded_once_without_run_or_model(
    db_path: Path,
) -> None:
    public, native = PublicBackend(failure="/api/v5/market/history-candles"), RuntimeBackend()
    config = RuntimeConfig(db_path, launch_url="http://localhost:4848/?token=synthetic")
    async with open_runtime(
        config, transport_factory=public.transport, connection=native, clock=TickClock()
    ) as scheduler:
        request_id = str(uuid4())
        scheduler.requests.enqueue(request_id, SYMBOL, "4h")
        result = await scheduler.run_once()
        assert result is not None and result.error_code is ErrorCode.FEATURE_NOT_FOUND
        assert scheduler.runs.get_run(request_id) is None
        assert len(public.requests) == 1 and public.closed == 1
        assert not native.calls
