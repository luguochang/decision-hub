"""真实临时上下游存储与完整原生审核事件；不访问网络或模型。"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from ..forecast.test_plan_inputs_support import plan_harness as plan_harness
from .test_forecast_support import ForecastHarness
from .test_model_turn_support import Backend, SimulatedCrash, frames
from .test_plan import plan_runner


class ReviewBackend(Backend):
    def __init__(self) -> None:
        super().__init__()
        self.response: dict[str, JsonValue] = {
            "verdict": "approve",
            "summary": "合成独立审核通过",
            "findings": [],
        }
        self.prompts: list[dict[str, JsonValue]] = []
        self.pending_session = ""
        self.pending_frames: list[dict[str, JsonValue]] = []

    async def rpc(
        self,
        method: str,
        request: dict[str, JsonValue],
        rpc_id: str,
    ) -> dict[str, JsonValue]:
        if method != "session/prompt":
            return await super().rpc(method, request, rpc_id)
        self.calls.append(method)
        self.prompts.append(dict(request))
        if self.on_prompt is not None:
            self.on_prompt()
        session = cast(str, request["sessionId"])
        history = self.history[session]
        generated = frames(rpc_id, len(history), len(history) // 4)
        data = cast(dict[str, JsonValue], cast(dict[str, JsonValue], generated[2]["event"])["data"])
        data["message"] = {"content": [{"type": "text", "text": json.dumps(self.response)}]}
        if self.crash_after_user:
            self.pending_session, self.pending_frames = session, generated[2:]
            history.extend(generated[:2])
            raise SimulatedCrash
        history.extend(generated)
        return {"accepted": True}


@dataclass
class ReviewHarness:
    forecast: ForecastHarness
    backend: ReviewBackend
    workspace: Path


@pytest.fixture
async def review_harness(plan_harness: ForecastHarness, tmp_path: Path) -> ReviewHarness:
    value = plan_harness
    await value.runner.run_until("r1", ResearchStage.FORECAST)
    complete = await plan_runner(value.env, tmp_path).run_until("r1", ResearchStage.PLAN)
    assert complete.stage is ResearchStage.REVIEW
    return ReviewHarness(value, ReviewBackend(), tmp_path)
