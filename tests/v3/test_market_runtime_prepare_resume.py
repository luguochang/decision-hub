"""PREPARE 已冻结后崩溃，重启即使政策变更也只核验原件。"""

from pathlib import Path
from uuid import uuid4

import pytest

from apps.worker_v3.runtime import open_runtime
from apps.worker_v3.runtime_config import RuntimeConfig
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.plan_cost_models import initial_paper_cost_policy
from packages.core_v3.research.runner_types import StageContext, StageHandler, StageResult
from packages.core_v3.research.state_machine import ResearchStage

from .research.test_model_turn_support import SimulatedCrash
from .test_market_runtime_support import RuntimeBackend, TickClock
from .test_public_inputs_support import SYMBOL, PublicBackend


class CrashAfterFreeze:
    def __init__(self, original: StageHandler) -> None:
        self.original = original

    async def execute(self, context: StageContext) -> StageResult:
        await self.original.execute(context)
        raise SimulatedCrash

    async def resume(self, context: StageContext) -> StageResult:
        return await self.original.resume(context)


async def test_prepare_recovery_never_queries_late_rows_or_refreezes_new_policy(
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    public, native, clock = PublicBackend(), RuntimeBackend(), TickClock()
    config = RuntimeConfig(db_path, launch_url="http://localhost:4848/?token=synthetic")
    request_id = str(uuid4())
    async with open_runtime(
        config, transport_factory=public.transport, connection=native, clock=clock
    ) as scheduler:
        assert scheduler.runner is not None
        original = scheduler.runner.handlers[ResearchStage.PREPARE]
        scheduler.runner.handlers[ResearchStage.PREPARE] = CrashAfterFreeze(original)
        scheduler.requests.enqueue(request_id, SYMBOL, "4h")
        with pytest.raises(SimulatedCrash):
            await scheduler.run_once()
        old = scheduler.runs.get_run(request_id)
        assert old is not None and old.stage is ResearchStage.PREPARE
    new_policy = initial_paper_cost_policy(clock()).model_copy(update={"version": 2})
    config.policy_path.write_text(new_policy.model_dump_json(), encoding="utf-8")

    def forbidden(*_: object, **__: object) -> None:
        raise AssertionError("冻结恢复不得查询特征仓库")

    monkeypatch.setattr(FeatureStore, "get_features_as_of", forbidden)
    async with open_runtime(
        config, transport_factory=public.transport, connection=native, clock=clock
    ) as reopened:
        assert reopened.runner is not None
        current = await reopened.runner.run_until(request_id, ResearchStage.PREPARE)
        assert current.stage is ResearchStage.EVIDENCE
        assert current.as_of == old.as_of
        assert current.checkpoint == old.checkpoint
        assert not native.calls
