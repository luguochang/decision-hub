"""三个明确合成视角共享真实冻结输入与原生会话录制，无网络或模型。"""

import json
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.forecast.input_models import ForecastInputs
from packages.core_v3.forecast.llm_adjuster import LlmAdjuster
from packages.core_v3.forecast.llm_models import ForecastView
from packages.core_v3.research.model_turn import ModelTurnExecutor
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.stage_forecast import ForecastStage
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from ..forecast.test_inputs import ForecastEnvironment
from ..forecast.test_inputs import forecast_environment as forecast_environment
from .test_model_turn_support import Backend, SimulatedCrash, frames


class ThreeViewBackend(Backend):
    def __init__(self, *, crash_second: bool = False, bad_second: bool = False) -> None:
        super().__init__()
        self.crash_second, self.bad_second = crash_second, bad_second
        self.prompts: list[dict[str, JsonValue]] = []
        self.pending_session = ""
        self.pending_frames: list[dict[str, JsonValue]] = []

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        if method != "session/prompt":
            return await super().rpc(method, request, rpc_id)
        self.calls.append(method)
        self.prompts.append(deepcopy(request))
        index = (len(self.prompts) - 1) % 3
        probabilities = (
            {"up": 0.5, "down": 0.25, "neutral": 0.25},
            {"up": 0.4, "down": 0.35, "neutral": 0.25},
            {"up": 0.6, "down": 0.2, "neutral": 0.2},
        )[index]
        if index == 1 and self.bad_second:
            probabilities = {"up": 1.0, "down": 1.0, "neutral": 1.0}
        response = {
            "probabilities": probabilities,
            "adjustment_reason": f"synthetic-view-answer-{index}",
            "evidence_source_ids": ["synthetic:0"],
        }
        session = cast(str, request["sessionId"])
        history = self.history[session]
        generated = frames(rpc_id, len(history), len(history) // 4)
        data = cast(dict[str, JsonValue], cast(dict[str, JsonValue], generated[2]["event"])["data"])
        data["message"] = {"content": [{"type": "text", "text": json.dumps(response)}]}
        if index == 1 and self.crash_second:
            self.pending_session, self.pending_frames = session, generated[2:]
            history.extend(generated[:2])
            raise SimulatedCrash
        history.extend(generated)
        return {"accepted": True}


class TrackingAdjuster(LlmAdjuster):
    def __init__(self, executor: ModelTurnExecutor) -> None:
        super().__init__(executor)
        self.inputs: list[ForecastInputs] = []

    async def estimate(
        self,
        context: StageContext,
        inputs: ForecastInputs,
        *,
        view_key: str = "balanced",
        role: str = "综合判断",
    ) -> ForecastView:
        self.inputs.append(inputs)
        return await super().estimate(context, inputs, view_key=view_key, role=role)


@dataclass
class ForecastHarness:
    env: ForecastEnvironment
    backend: ThreeViewBackend
    adjuster: TrackingAdjuster
    stage: ForecastStage
    runner: ResearchRunner
    workspace: Path


def make_harness(
    env: ForecastEnvironment,
    tmp_path: Path,
    backend: ThreeViewBackend | None = None,
    *,
    offline: bool = False,
) -> ForecastHarness:
    backend = ThreeViewBackend() if backend is None else backend
    adjuster = TrackingAdjuster(
        ModelTurnExecutor(
            env.cassettes, env.logs, tmp_path, manager_factory=None if offline else backend.factory
        )
    )
    stage = ForecastStage(
        env.features, env.artifacts, env.cassettes, env.executions, adjuster, session_logs=env.logs
    )
    return ForecastHarness(
        env,
        backend,
        adjuster,
        stage,
        ResearchRunner(env.runs, {ResearchStage.FORECAST: stage}),
        tmp_path,
    )


@pytest.fixture
def forecast_stage(forecast_environment: ForecastEnvironment, tmp_path: Path) -> ForecastHarness:
    return make_harness(forecast_environment, tmp_path)
