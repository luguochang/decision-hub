"""第二槽受理不明时只观察，已成功或坏业务原答只离线重新核验。"""

from copy import deepcopy
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchState

from ..forecast.test_inputs import ForecastEnvironment
from .test_forecast_support import ThreeViewBackend, make_harness
from .test_forecast_support import forecast_environment as forecast_environment
from .test_model_turn_support import SimulatedCrash


async def test_second_slot_crash_replays_first_observes_second_and_sends_only_third(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
) -> None:
    env, backend = forecast_environment, ThreeViewBackend(crash_second=True)
    first = make_harness(env, tmp_path, backend)
    with pytest.raises(SimulatedCrash):
        await first.runner.run_until("r1", ResearchStage.FORECAST)
    stopped = env.runs.get_run("r1")
    assert stopped is not None and stopped.state is ResearchState.RUNNING
    assert "forecast" not in stopped.checkpoint and len(backend.prompts) == 2
    views = deepcopy(cast(dict[str, JsonValue], stopped.checkpoint["forecast_views"]))
    assert set(views) == {"macro"}
    views["macro"] = {"cached": "forged business result must not be trusted"}
    env.runs.save_checkpoint("r1", {**stopped.checkpoint, "forecast_views": views}, stopped.version)
    first_session = cast(str, backend.prompts[0]["sessionId"])
    backend.history[backend.pending_session].extend(backend.pending_frames)
    reopened = make_harness(env, tmp_path, backend)
    run = await reopened.runner.run_until("r1", ResearchStage.FORECAST)
    assert run.stage is ResearchStage.PLAN and len(backend.prompts) == 3
    assert backend.follows.count(first_session) == 1
    assert backend.follows.count(backend.pending_session) == 2
    assert backend.calls.count("session/create") == 3
    turns = cast(dict[str, JsonValue], run.checkpoint["model_turns"])
    assert {
        key: cast(dict[str, JsonValue], turns["forecast:" + key])["mode"]
        for key in ("macro", "flows", "price")
    } == {"macro": "replay", "flows": "observe", "price": "send"}
    assert len(reopened.adjuster.inputs) == 3
    assert all(item is reopened.adjuster.inputs[0] for item in reopened.adjuster.inputs)


async def test_bad_second_business_response_only_replays_failure_after_reopening(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
) -> None:
    env, backend = forecast_environment, ThreeViewBackend(bad_second=True)
    first = make_harness(env, tmp_path, backend)
    with pytest.raises(CoreError) as failed:
        await first.runner.run_until("r1", ResearchStage.FORECAST)
    assert failed.value.code is ErrorCode.PROBABILITY_SUM_INVALID
    before_calls, before_factories = list(backend.calls), backend.factories
    run = env.runs.get_run("r1")
    assert run is not None and run.state is ResearchState.FAILED
    assert "forecast" not in run.checkpoint
    run = env.runs.resume_failed("r1", run.version)
    env.runs.save_checkpoint(
        "r1", {**run.checkpoint, "forecast": {"cached": "old success"}}, run.version
    )
    offline = make_harness(env, tmp_path, backend, offline=True)
    with pytest.raises(CoreError) as restored:
        await offline.runner.run_until("r1", ResearchStage.FORECAST)
    assert restored.value.code is failed.value.code
    assert backend.calls == before_calls and backend.factories == before_factories
    current = env.runs.get_run("r1")
    assert current is not None and "forecast" not in current.checkpoint
    turns = cast(dict[str, JsonValue], current.checkpoint["model_turns"])
    assert "forecast:price" not in turns
    assert len(offline.adjuster.inputs) == 2
