"""完整 PLAN 输入须逐项证明当前预测，恢复只读原件且不追新来源。"""

import sqlite3
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.plan_inputs import load_plan_inputs
from packages.core_v3.research.model_turn_models import ModelTurnExecution, canonical
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from ..research.test_forecast_support import ForecastHarness, ThreeViewBackend
from ..research.test_model_turn_support import SimulatedCrash
from .test_plan_inputs_support import plan_harness as plan_harness
from .test_plan_inputs_support import seed_costs


async def test_complete_inputs_reopen_without_model_or_adopting_late_costs(
    plan_harness: ForecastHarness,
    tmp_path: Path,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await value.runner.run_until("r1", ResearchStage.FORECAST)
    before = deepcopy(run.checkpoint)
    loaded = await load_plan_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=tmp_path,
        session_logs=env.logs,
    )
    assert loaded.inputs.run_id == loaded.costs.run_id == loaded.forecast.run_id == "r1"
    assert loaded.costs.quote.funding_rate == "0.001"
    assert loaded.forecast.probabilities == {"up": 0.5, "down": 0.25, "neutral": 0.25}
    seed_costs(env.features, "0.5", 1)
    calls = list(value.backend.calls)
    reopened = await load_plan_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=tmp_path,
        session_logs=env.logs,
    )
    assert reopened == loaded and value.backend.calls == calls
    current = env.runs.get_run("r1")
    assert current is not None and current.checkpoint == before and current.version == run.version


async def test_resumed_three_roles_verify_actual_replay_observe_and_send_segments(
    plan_harness: ForecastHarness,
    tmp_path: Path,
) -> None:
    value, env = plan_harness, plan_harness.env
    assert isinstance(value.backend, ThreeViewBackend)
    value.backend.crash_second = True
    with pytest.raises(SimulatedCrash):
        await value.runner.run_until("r1", ResearchStage.FORECAST)
    value.backend.history[value.backend.pending_session].extend(value.backend.pending_frames)
    run = await value.runner.run_until("r1", ResearchStage.FORECAST)
    loaded = await load_plan_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=tmp_path,
        session_logs=env.logs,
    )
    assert len(loaded.forecast.views) == 3 and len(value.backend.prompts) == 3
    groups = cast(dict[str, JsonValue], run.checkpoint["model_turns"])
    assert {
        key: cast(dict[str, JsonValue], groups["forecast:" + key])["mode"]
        for key in ("macro", "flows", "price")
    } == {"macro": "replay", "flows": "observe", "price": "send"}


@pytest.mark.parametrize("original", ["intent", "outcome", "training", "cost"])
async def test_missing_original_is_never_recreated_from_checkpoint(
    plan_harness: ForecastHarness,
    tmp_path: Path,
    original: str,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await value.runner.run_until("r1", ResearchStage.FORECAST)
    before = deepcopy(run.checkpoint)
    if original in ("intent", "outcome"):
        turns = cast(dict[str, JsonValue], run.checkpoint["model_turns"])
        execution = ModelTurnExecution.model_validate_json(canonical(turns["forecast:macro"]))
        channel = execution.cassette_id + (
            ":model-turn-intent" if original == "intent" else ":dsh-outcomes"
        )
        with closing(sqlite3.connect(env.cassettes.db_path)) as db:
            row = db.execute(
                "SELECT content_sha256 FROM cassettes WHERE cassette_id=? AND sequence=0",
                (channel,),
            ).fetchone()
        path = env.cassettes.directory / (str(row[0]) + ".json")
    else:
        reference = cast(
            dict[str, JsonValue],
            run.checkpoint["base_rate_inputs" if original == "training" else "plan_cost_inputs"],
        )
        assert isinstance(reference["manifest_sha256"], str)
        path = env.artifacts.directory / reference["manifest_sha256"]
    path.unlink()
    with pytest.raises(CoreError):
        await load_plan_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
            session_logs=env.logs,
        )
    assert not path.exists()
    current = env.runs.get_run("r1")
    assert current is not None and current.checkpoint == before


async def test_workspace_and_noncurrent_run_object_are_not_authorized(
    plan_harness: ForecastHarness,
    tmp_path: Path,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await value.runner.run_until("r1", ResearchStage.FORECAST)
    for selected, workspace in (
        (run, tmp_path / "different"),
        (replace(run, run_id="other"), tmp_path),
    ):
        with pytest.raises(CoreError):
            await load_plan_inputs(
                selected,
                env.features,
                env.artifacts,
                env.cassettes,
                env.executions,
                workspace_path=workspace,
                session_logs=env.logs,
            )
