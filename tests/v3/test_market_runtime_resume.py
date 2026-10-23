"""真实完成 EVIDENCE 后进程退出，新 runtime 恢复同 run 不再次收取行情。"""

from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from apps.worker_v3.runtime import open_runtime
from apps.worker_v3.runtime_config import RuntimeConfig
from packages.core_v3.research.runner_types import StageContext, StageHandler, StageResult
from packages.core_v3.research.state_machine import ResearchStage, ResearchState

from .research.test_model_turn_support import SimulatedCrash
from .test_market_runtime_support import RuntimeBackend, TickClock
from .test_public_inputs_support import SYMBOL, PublicBackend


class CrashAtForecast:
    def __init__(self, original: StageHandler) -> None:
        self.original = original

    async def execute(self, context: StageContext) -> StageResult:
        context.save_checkpoint({**context.run.checkpoint, "synthetic_crash": True})
        raise SimulatedCrash

    async def resume(self, context: StageContext) -> StageResult:
        return await self.original.resume(context)


async def test_reopened_active_run_uses_frozen_inputs_and_completes_remaining_stages(
    db_path: Path,
) -> None:
    public, native, clock = PublicBackend(), RuntimeBackend(), TickClock()
    config = RuntimeConfig(db_path, launch_url="http://localhost:4848/?token=synthetic")
    request_id = str(uuid4())
    async with open_runtime(
        config, transport_factory=public.transport, connection=native, clock=clock
    ) as scheduler:
        assert scheduler.runner is not None
        original = scheduler.runner.handlers[ResearchStage.FORECAST]
        scheduler.runner.handlers[ResearchStage.FORECAST] = CrashAtForecast(original)
        scheduler.requests.enqueue(request_id, SYMBOL, "4h")
        with pytest.raises(SimulatedCrash):
            await scheduler.run_once()
        first = scheduler.runs.get_run(request_id)
        assert first is not None and first.stage is ResearchStage.FORECAST
        assert len(native.prompts) == 1
    count = len(public.requests)

    def forbidden() -> httpx.BaseTransport:
        raise AssertionError("已有真实 run 不得重复采集")

    async with open_runtime(
        config, transport_factory=forbidden, connection=native, clock=clock
    ) as reopened:
        result = await reopened.run_once()
        assert result is not None and result.error_code is None
        final = reopened.runs.get_run(request_id)
        assert final is not None and final.state is ResearchState.PUBLISHED
        assert final.as_of == first.as_of
        assert final.checkpoint["prepared"] == first.checkpoint["prepared"]
        assert final.checkpoint["base_rate_inputs"] == first.checkpoint["base_rate_inputs"]
        assert len(native.prompts) == 5
    assert len(public.requests) == count
