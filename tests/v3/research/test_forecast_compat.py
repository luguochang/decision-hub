"""T-202 单视角已有真实原答但未完成 attempt 时，后继三角色仍独立执行。"""

from pathlib import Path
from typing import cast

from packages.core_v3.forecast.inputs import load_forecast_inputs
from packages.core_v3.forecast.llm_adjuster import LlmAdjuster
from packages.core_v3.research.model_turn import ModelTurnExecutor
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from ..forecast.test_inputs import ForecastEnvironment
from ..forecast.test_llm_adjuster import output
from ..forecast.test_llm_replay import ForecastBackend
from .test_forecast_support import ThreeViewBackend, make_harness
from .test_forecast_support import forecast_environment as forecast_environment


async def test_existing_single_view_without_round_marker_is_archived_before_three_new_sessions(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
) -> None:
    env = forecast_environment
    loaded = await load_forecast_inputs(
        env.run, env.features, env.artifacts, env.cassettes, env.executions
    )
    old_attempt = env.executions.begin(env.run)
    context = StageContext(env.executions, env.run, old_attempt.attempt_id)
    single = ForecastBackend(output())
    balanced = await LlmAdjuster(
        ModelTurnExecutor(env.cassettes, env.logs, tmp_path, manager_factory=single.factory)
    ).estimate(context, loaded)
    assert "forecast_round" not in context.run.checkpoint
    old_raw = cast(dict[str, JsonValue], context.run.checkpoint["model_turns"])["forecast:balanced"]
    old_segments = cast(dict[str, JsonValue], context.run.checkpoint["model_turn_segments"])[
        "forecast:balanced"
    ]

    class CheckedBackend(ThreeViewBackend):
        async def rpc(
            self, method: str, request: dict[str, JsonValue], rpc_id: str
        ) -> dict[str, JsonValue]:
            if method == "session/prompt":
                actual = env.runs.get_run("r1")
                assert actual is not None and "forecast_round" in actual.checkpoint
                assert actual.checkpoint["forecast_history"] == [
                    {"forecast_views": {"balanced": balanced.model_dump(mode="json")}}
                ]
                assert "balanced" not in cast(
                    dict[str, JsonValue], actual.checkpoint.get("forecast_views", {})
                )
            return await super().rpc(method, request, rpc_id)

    backend = CheckedBackend()
    value = make_harness(env, tmp_path, backend)
    run = await value.runner.run_until("r1", ResearchStage.FORECAST)
    assert run.stage is ResearchStage.PLAN
    assert env.executions.get_attempt(old_attempt.attempt_id).status == "superseded"
    assert len(backend.prompts) == 3 and single.calls.count("session/prompt") == 1
    assert all(prompt["sessionId"] != balanced.session_id for prompt in backend.prompts)
    assert set(cast(dict[str, JsonValue], run.checkpoint["forecast_views"])) == {
        "macro",
        "flows",
        "price",
    }
    assert cast(dict[str, JsonValue], run.checkpoint["model_turns"])["forecast:balanced"] == old_raw
    assert (
        cast(dict[str, JsonValue], run.checkpoint["model_turn_segments"])["forecast:balanced"]
        == old_segments
    )
