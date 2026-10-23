"""合成处理器验证真实数据库中的逐阶段执行与暂停，不调用模型。"""

from collections.abc import Mapping
from datetime import datetime

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.runner_types import StageContext, StageHandler, StageResult
from packages.core_v3.research.state_machine import (
    JsonValue,
    ResearchStage,
    ResearchState,
    ResearchStore,
)


class SyntheticHandler:
    def __init__(self, name: str, calls: list[str], *, report_id: str | None = None) -> None:
        self.name = name
        self.calls = calls
        self.report_id = report_id

    async def execute(self, context: StageContext) -> StageResult:
        self.calls.append(self.name)
        checkpoint: dict[str, JsonValue] = {**context.run.checkpoint, self.name: True}
        if self.report_id is not None:
            checkpoint["report_id"] = self.report_id
        return StageResult(checkpoint)

    async def resume(self, context: StageContext) -> StageResult:
        self.calls.append("resume:" + self.name)
        return StageResult(context.run.checkpoint)


def all_handlers(
    calls: list[str], report_id: str | None = "synthetic:report"
) -> Mapping[ResearchStage, StageHandler]:
    return {
        stage: SyntheticHandler(
            stage.value, calls, report_id=report_id if stage is ResearchStage.PUBLISH else None
        )
        for stage in ResearchStage
        if stage not in (ResearchStage.DONE, ResearchStage.FAILED)
    }


@pytest.mark.asyncio
async def test_complete_flow_and_published_run_are_never_reexecuted(
    research_store: ResearchStore, as_of: datetime
) -> None:
    research_store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    calls: list[str] = []
    runner = ResearchRunner(research_store, all_handlers(calls))
    assert await runner.run_research("r1") == "synthetic:report"
    assert calls == ["prepare", "evidence", "forecast", "plan", "review", "publish"]
    assert await runner.run_research("r1") == "synthetic:report"
    assert len(calls) == 6


@pytest.mark.asyncio
async def test_missing_handler_pauses_without_inventing_completion(
    research_store: ResearchStore, as_of: datetime
) -> None:
    research_store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    calls: list[str] = []
    runner = ResearchRunner(
        research_store, {ResearchStage.PREPARE: SyntheticHandler("prepare", calls)}
    )
    run = await runner.run_until("r1", ResearchStage.DONE)
    assert run.state is ResearchState.RUNNING and run.stage is ResearchStage.EVIDENCE
    assert calls == ["prepare"]
    with pytest.raises(CoreError) as caught:
        await runner.run_research("r1")
    assert caught.value.code is ErrorCode.STAGE_TRANSITION_INVALID
    assert calls == ["prepare"]


@pytest.mark.asyncio
@pytest.mark.parametrize("report_id", [None, "", "   "])
async def test_done_without_report_id_does_not_return_fake_id(
    research_store: ResearchStore, as_of: datetime, report_id: str | None
) -> None:
    research_store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    runner = ResearchRunner(research_store, all_handlers([], report_id))
    with pytest.raises(CoreError):
        await runner.run_research("r1")
    run = research_store.get_run("r1")
    assert run is not None and run.state is ResearchState.FAILED
    assert run.last_active_stage is ResearchStage.PUBLISH


@pytest.mark.asyncio
async def test_through_stage_stops_at_saved_next_stage(
    research_store: ResearchStore, as_of: datetime
) -> None:
    research_store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    calls: list[str] = []
    runner = ResearchRunner(research_store, all_handlers(calls))
    run = await runner.run_until("r1", ResearchStage.EVIDENCE)
    assert run.stage is ResearchStage.FORECAST
    assert calls == ["prepare", "evidence"]
    assert await runner.run_until("r1", ResearchStage.EVIDENCE) == run
