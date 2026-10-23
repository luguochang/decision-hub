"""合成完整主链验证审核输入只读重建，不信业务缓存。"""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.research.review_inputs import load_review_inputs
from packages.core_v3.research.state_machine import JsonValue, ResearchRun, ResearchStage

from ..forecast.test_plan_inputs_support import plan_harness as plan_harness
from .test_forecast_support import ForecastHarness
from .test_plan import plan_runner


async def ready(value: ForecastHarness, workspace: Path) -> ResearchRun:
    await value.runner.run_until("r1", ResearchStage.FORECAST)
    return await plan_runner(value.env, workspace).run_until("r1", ResearchStage.PLAN)


async def test_review_inputs_rebuild_plan_and_manifest_without_mutating_run(
    plan_harness: ForecastHarness,
    tmp_path: Path,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await ready(value, tmp_path)
    before, calls = deepcopy(run.checkpoint), list(value.backend.calls)
    loaded = await load_review_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=tmp_path,
        session_logs=env.logs,
    )
    assert loaded.plan.model_dump(mode="json") == run.checkpoint["plan"]
    assert loaded.plan.forecast == loaded.parents.forecast
    owner = env.executions.latest_attempt("r1", ResearchStage.PLAN)
    assert owner is not None
    assert loaded.input_manifest == {
        "run_id": run.run_id,
        "symbol": run.symbol,
        "horizon": run.horizon,
        "as_of": run.as_of.isoformat(),
        "target_end": loaded.plan.target_end.isoformat(),
        "prepared_sha256": digest(run.checkpoint["prepared"]),
        "evidence_sha256": digest(run.checkpoint["evidence"]),
        "base_rate_reference_sha256": digest(run.checkpoint["base_rate_inputs"]),
        "base_rate_result_sha256": digest(loaded.parents.inputs.base_rate.model_dump(mode="json")),
        "forecast_sha256": digest(run.checkpoint["forecast"]),
        "plan_cost_reference_sha256": digest(run.checkpoint["plan_cost_inputs"]),
        "cost_manifest_sha256": loaded.parents.costs.manifest_sha256,
        "plan_sha256": digest(run.checkpoint["plan"]),
        "forecast_inputs_sha256": digest(loaded.parents.inputs.input_manifest),
        "plan_attempt_id": owner.attempt_id,
    }
    current = env.runs.get_run("r1")
    assert current is not None and current.version == run.version and current.checkpoint == before
    assert value.backend.calls == calls


@pytest.mark.parametrize(
    "damage", ["missing", "missing_default", "price", "net", "cost", "unknown", "nan", "int_key"]
)
async def test_bad_plan_rejected_without_repairing_checkpoint_or_calling_model(
    plan_harness: ForecastHarness,
    tmp_path: Path,
    damage: str,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await ready(value, tmp_path)
    checkpoint = deepcopy(run.checkpoint)
    plan = cast(dict[str, JsonValue], checkpoint["plan"])
    if damage == "missing":
        del checkpoint["plan"]
    elif damage == "missing_default":
        del plan["expected_value"]
    elif damage == "price":
        plan["reference_price"] = "1"
    elif damage == "net":
        side = cast(dict[str, JsonValue], plan["long"])
        side["target_scenario"] = {
            "exit_price": "1",
            "gross_return": "0",
            "taker_cost": "0",
            "signed_funding_estimate": "0",
            "net_return": "999",
            "holding_until": plan["target_end"],
        }
    elif damage == "cost":
        plan["cost_inputs_sha256"] = "0" * 64
    elif damage == "unknown":
        plan["unapproved"] = True
    else:
        extension: object = float("nan") if damage == "nan" else {1: "invalid JSON key"}
        plan["unapproved"] = cast(JsonValue, extension)
    if damage in ("nan", "int_key"):
        selected = replace(run, checkpoint=checkpoint)
    else:
        selected = env.runs.save_checkpoint("r1", checkpoint, run.version)
    calls = list(value.backend.calls)
    with pytest.raises(CoreError) as caught:
        await load_review_inputs(
            selected,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
            session_logs=env.logs,
        )
    assert caught.value.code is ErrorCode.STAGE_TRANSITION_INVALID
    assert value.backend.calls == calls
    actual = env.runs.get_run("r1")
    assert actual is not None and actual.version == selected.version


@pytest.mark.parametrize(
    "stage", [ResearchStage.PLAN, ResearchStage.FORECAST, ResearchStage.PUBLISH]
)
async def test_default_review_loader_requires_actual_review_stage(
    plan_harness: ForecastHarness,
    tmp_path: Path,
    stage: ResearchStage,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await ready(value, tmp_path)
    selected = replace(run, stage=stage)
    with pytest.raises(CoreError):
        await load_review_inputs(
            selected,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
        )


async def test_publish_only_explicitly_reuses_upstream_plan_proof(
    plan_harness: ForecastHarness,
    tmp_path: Path,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await ready(value, tmp_path)
    run = env.runs.transition("r1", ResearchStage.PUBLISH, run.checkpoint, run.version)
    with pytest.raises(CoreError):
        await load_review_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
        )
    loaded = await load_review_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=tmp_path,
        expected_stage=ResearchStage.PUBLISH,
    )
    assert loaded.plan.model_dump(mode="json") == run.checkpoint["plan"]
