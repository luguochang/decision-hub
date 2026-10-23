"""新轮次先归档旧成功；归档与 marker 同次CAS，崩溃接管不重复归档。"""

import sqlite3
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.input_models import ForecastInputs
from packages.core_v3.research import stage_forecast as stage_module
from packages.core_v3.research.state_machine import JsonValue, ResearchRun, ResearchStage

from ..forecast.test_inputs import ForecastEnvironment
from .test_forecast_support import ForecastHarness, ThreeViewBackend, make_harness
from .test_forecast_support import forecast_environment as forecast_environment
from .test_model_turn_support import SimulatedCrash


async def complete_then_new_evidence(value: ForecastHarness) -> ResearchRun:
    env = value.env
    run = await value.runner.run_until("r1", ResearchStage.FORECAST)
    assert run.stage is ResearchStage.PLAN
    for stage in (ResearchStage.REVIEW, ResearchStage.EVIDENCE):
        run = env.runs.transition("r1", stage, run.checkpoint, run.version)
    env.connection.offline = False
    run = await env.runner.run_until("r1", ResearchStage.EVIDENCE)
    env.connection.offline = True
    env.run = run
    return run


async def test_new_round_archives_old_success_before_loading_invalid_training_reference(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
) -> None:
    env = forecast_environment
    value = make_harness(env, tmp_path)
    run = await complete_then_new_evidence(value)
    old = {
        key: deepcopy(run.checkpoint[key])
        for key in ("forecast", "forecast_views", "forecast_round")
    }
    raw = deepcopy(run.checkpoint["model_turns"])
    checkpoint = deepcopy(run.checkpoint)
    cast(dict[str, JsonValue], checkpoint["base_rate_inputs"])["manifest_sha256"] = "0" * 64
    env.runs.save_checkpoint("r1", checkpoint, run.version)
    with pytest.raises(CoreError):
        await value.runner.run_until("r1", ResearchStage.FORECAST)
    failed = env.runs.get_run("r1")
    assert (
        failed is not None
        and "forecast" not in failed.checkpoint
        and "forecast_views" not in failed.checkpoint
    )
    assert failed.checkpoint["forecast_history"] == [old]
    assert failed.checkpoint["model_turns"] == raw
    assert len(value.backend.prompts) == 3


@pytest.mark.parametrize("point", ["before_handler", "after_archive"])
async def test_new_round_crash_archives_old_results_once_and_never_reuses_old_raw_success(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    point: str,
) -> None:
    env = forecast_environment
    value = make_harness(env, tmp_path)
    run = await complete_then_new_evidence(value)
    old = {
        key: deepcopy(run.checkpoint[key])
        for key in ("forecast", "forecast_views", "forecast_round")
    }
    original_loader = stage_module.load_forecast_inputs
    if point == "before_handler":
        env.executions.begin(run)
    else:

        async def crash(*args: object, **kwargs: object) -> ForecastInputs:
            raise SimulatedCrash

        monkeypatch.setattr(stage_module, "load_forecast_inputs", crash)
        with pytest.raises(SimulatedCrash):
            await value.runner.run_until("r1", ResearchStage.FORECAST)
        interrupted = env.runs.get_run("r1")
        assert interrupted is not None and interrupted.checkpoint["forecast_history"] == [old]
        monkeypatch.setattr(stage_module, "load_forecast_inputs", original_loader)
    reopened = make_harness(env, tmp_path, value.backend)
    complete = await reopened.runner.run_until("r1", ResearchStage.FORECAST)
    assert complete.stage is ResearchStage.PLAN and complete.checkpoint["forecast_history"] == [old]
    assert len(value.backend.prompts) == 6
    history = cast(dict[str, JsonValue], complete.checkpoint["model_turn_history"])
    assert all(
        len(cast(list[JsonValue], history["forecast:" + key])) == 1
        for key in ("macro", "flows", "price")
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("run_id", "foreign"),
        ("schema_version", True),
        ("input_sha256", "0" * 64),
        ("upstream_sha256", {"evidence": "0" * 64}),
    ],
)
async def test_corrupted_round_marker_fails_before_any_new_model_effect(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
    field: str,
    value: JsonValue,
) -> None:
    env, backend = forecast_environment, ThreeViewBackend(crash_second=True)
    stage = make_harness(env, tmp_path, backend)
    with pytest.raises(SimulatedCrash):
        await stage.runner.run_until("r1", ResearchStage.FORECAST)
    stopped = env.runs.get_run("r1")
    assert stopped is not None
    checkpoint = deepcopy(stopped.checkpoint)
    cast(dict[str, JsonValue], checkpoint["forecast_round"])[field] = value
    env.runs.save_checkpoint("r1", checkpoint, stopped.version)
    before = list(backend.calls)
    reopened = make_harness(env, tmp_path, backend)
    with pytest.raises(CoreError):
        await reopened.runner.run_until("r1", ResearchStage.FORECAST)
    assert backend.calls == before


async def test_foreign_completed_owner_cannot_claim_the_current_forecast_round(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
) -> None:
    env, backend = forecast_environment, ThreeViewBackend(crash_second=True)
    value = make_harness(env, tmp_path, backend)
    with pytest.raises(SimulatedCrash):
        await value.runner.run_until("r1", ResearchStage.FORECAST)
    foreign = env.runs.create_run("foreign", env.run.symbol, "4h", env.run.as_of)
    for target in (ResearchStage.PREPARE, ResearchStage.EVIDENCE, ResearchStage.FORECAST):
        foreign = env.runs.transition("foreign", target, {}, foreign.version)
    owner = env.executions.begin(foreign)
    env.executions.complete(owner.attempt_id, ResearchStage.PLAN, {}, foreign.version)
    stopped = env.runs.get_run("r1")
    assert stopped is not None
    checkpoint = deepcopy(stopped.checkpoint)
    cast(dict[str, JsonValue], checkpoint["forecast_round"])["attempt_id"] = owner.attempt_id
    env.runs.save_checkpoint("r1", checkpoint, stopped.version)
    before = list(backend.calls)
    with pytest.raises(CoreError):
        await value.runner.run_until("r1", ResearchStage.FORECAST)
    assert backend.calls == before


async def test_cyclic_true_attempt_lineage_is_rejected_before_loading_or_model_calls(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
) -> None:
    env, backend = forecast_environment, ThreeViewBackend(crash_second=True)
    value = make_harness(env, tmp_path, backend)
    with pytest.raises(SimulatedCrash):
        await value.runner.run_until("r1", ResearchStage.FORECAST)
    stopped = env.runs.get_run("r1")
    assert stopped is not None
    marker = cast(dict[str, JsonValue], stopped.checkpoint["forecast_round"])
    with closing(sqlite3.connect(env.runs.db_path)) as db, db:
        db.execute("DROP TRIGGER research_attempts_freeze_identity")
        db.execute(
            "UPDATE research_stage_attempts SET previous_attempt_id=? WHERE attempt_id=?",
            (marker["attempt_id"], marker["attempt_id"]),
        )
    before = list(backend.calls)
    with pytest.raises(CoreError) as caught:
        await value.runner.run_until("r1", ResearchStage.FORECAST)
    assert caught.value.context["reason"] == "model_turn_attempt_cycle"
    assert backend.calls == before
