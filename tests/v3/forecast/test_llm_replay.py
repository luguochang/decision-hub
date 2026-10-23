"""真实冻结来源+原生模型录制：业务失败恢复只重新验证原答，不再调用模型。"""

from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.inputs import load_forecast_inputs
from packages.core_v3.forecast.llm_adjuster import LlmAdjuster
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.model_turn import ModelTurnExecutor
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue

from ..research.test_model_turn_support import Backend, frames
from .test_inputs import ForecastEnvironment, forecast_environment
from .test_llm_adjuster import canonical, output

__all__ = ["forecast_environment"]


class ForecastBackend(Backend):
    def __init__(self, response: dict[str, JsonValue]) -> None:
        super().__init__()
        self.response = response

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        if method != "session/prompt":
            return await super().rpc(method, request, rpc_id)
        self.calls.append(method)
        session_id = request["sessionId"]
        assert isinstance(session_id, str)
        history = self.history[session_id]
        generated = frames(rpc_id, len(history), len(history) // 4)
        event = generated[2]["event"]
        assert isinstance(event, dict)
        data = event["data"]
        assert isinstance(data, dict)
        data["message"] = {"content": [{"type": "text", "text": canonical(self.response)}]}
        history.extend(generated)
        return {"accepted": True}


async def test_verified_inputs_native_turn_and_same_attempt_offline_replay_are_equal(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
) -> None:
    env = forecast_environment
    loaded = await load_forecast_inputs(
        env.run, env.features, env.artifacts, env.cassettes, env.executions, session_logs=env.logs
    )
    attempt = env.executions.begin(env.run)
    context = StageContext(env.executions, env.run, attempt.attempt_id)
    backend = ForecastBackend(output())
    online = LlmAdjuster(
        ModelTurnExecutor(env.cassettes, env.logs, tmp_path, manager_factory=backend.factory)
    )
    first = await online.estimate(context, loaded)
    assert first.reference_price == "123.4500" and first.evidence_source_ids == ("synthetic:0",)
    assert len(env.logs.read(first.session_id)) == 4
    reopened = CassetteStore(env.cassettes.db_path, env.cassettes.directory)
    offline = LlmAdjuster(ModelTurnExecutor(reopened, env.logs, tmp_path))
    second = await offline.estimate(context, loaded)
    assert second == first
    assert backend.factories == 1 and backend.calls.count("session/prompt") == 1


async def test_business_bad_distribution_reopens_raw_original_after_new_attempt_without_factory(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
) -> None:
    env = forecast_environment
    loaded = await load_forecast_inputs(
        env.run, env.features, env.artifacts, env.cassettes, env.executions, session_logs=env.logs
    )
    attempt = env.executions.begin(env.run)
    context = StageContext(env.executions, env.run, attempt.attempt_id)
    response: dict[str, JsonValue] = {
        **output(),
        "probabilities": {"up": 1, "down": 1, "neutral": 1},
    }
    backend = ForecastBackend(response)
    online = LlmAdjuster(
        ModelTurnExecutor(env.cassettes, env.logs, tmp_path, manager_factory=backend.factory)
    )
    with pytest.raises(CoreError) as first:
        await online.estimate(context, loaded)
    assert first.value.code is ErrorCode.PROBABILITY_SUM_INVALID
    slots = context.run.checkpoint["model_turns"]
    assert isinstance(slots, dict) and isinstance(slots["forecast:balanced"], dict)
    old = cast(dict[str, JsonValue], slots["forecast:balanced"])
    assert old["turn_recorded"] is True
    attempt = env.executions.begin(context.run)
    resumed = StageContext(env.executions, context.run, attempt.attempt_id)
    reopened = CassetteStore(env.cassettes.db_path, env.cassettes.directory)
    offline = LlmAdjuster(ModelTurnExecutor(reopened, env.logs, tmp_path))
    with pytest.raises(CoreError) as second:
        await offline.estimate(resumed, loaded)
    assert second.value.code is ErrorCode.PROBABILITY_SUM_INVALID
    assert "forecast_views" not in resumed.run.checkpoint
    assert backend.factories == 1 and backend.calls.count("session/prompt") == 1
