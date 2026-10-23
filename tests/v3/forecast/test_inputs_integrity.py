"""检查点缓存、旧轮次材料或跨研究 owner 都不能替代真实上游证明。"""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from typing import cast

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.storage import Feature
from packages.core_v3.forecast.input_models import ForecastInputs
from packages.core_v3.forecast.inputs import load_forecast_inputs
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from .test_base_rate import AS_OF
from .test_inputs import ForecastEnvironment
from .test_inputs import forecast_environment as forecast_environment


async def load(env: ForecastEnvironment) -> ForecastInputs:
    return await load_forecast_inputs(
        env.run, env.features, env.artifacts, env.cassettes, env.executions, session_logs=env.logs
    )


@pytest.mark.parametrize(
    "change",
    [
        "bundle_run",
        "bundle_quote",
        "bundle_claim",
        "bundle_request",
        "bundle_known",
        "bundle_original",
        "execution_sha",
        "execution_prompt",
        "execution_run",
        "turn",
        "session",
        "prepared",
        "training",
        "bool_turn",
    ],
)
async def test_tampered_current_upstream_is_rejected_without_checkpoint_mutation(
    forecast_environment: ForecastEnvironment,
    change: str,
) -> None:
    env = forecast_environment
    checkpoint = deepcopy(env.run.checkpoint)
    bundle = cast(dict[str, JsonValue], checkpoint["evidence"])
    items = cast(list[dict[str, JsonValue]], bundle["items"])
    execution = cast(dict[str, JsonValue], checkpoint["evidence_execution"])
    if change.startswith("bundle_"):
        mapping = {
            "bundle_run": (bundle, "run_id", "foreign"),
            "bundle_quote": (items[0], "quote", "forged quote"),
            "bundle_claim": (items[0], "claim", "forged claim"),
            "bundle_request": (bundle, "request_id", "foreign"),
            "bundle_known": (items[0], "known_at", AS_OF.isoformat()),
            "bundle_original": (items[0], "artifact_observation_id", "0" * 64),
        }
        target, key, value = mapping[change]
        target[key] = value
    elif change == "execution_sha":
        execution["prepared_sha256"] = "0" * 64
    elif change == "execution_prompt":
        cast(dict[str, JsonValue], execution["intent"])["text"] = "forged prompt"
    elif change == "execution_run":
        execution["run_id"] = "foreign"
    elif change == "turn":
        cast(dict[str, JsonValue], checkpoint["evidence_turn"])["end_seq"] = 999
    elif change == "session":
        checkpoint["evidence_session"] = {"session_id": "foreign", "status": "ready"}
    elif change == "prepared":
        prepared = cast(dict[str, JsonValue], checkpoint["prepared"])
        prepared_items = cast(list[dict[str, JsonValue]], prepared["features"])
        cast(dict[str, JsonValue], prepared_items[0]["data"])["close"] = "9999"
    elif change == "training":
        cast(dict[str, JsonValue], checkpoint["base_rate_inputs"])["run_id"] = "foreign"
    else:
        bundle["turn"] = True
    env.run = env.runs.save_checkpoint("r1", checkpoint, env.run.version)
    before = env.run
    with pytest.raises(CoreError):
        await load(env)
    assert env.runs.get_run("r1") == before


async def test_late_rows_and_forged_cached_result_cannot_change_verified_inputs(
    forecast_environment: ForecastEnvironment,
) -> None:
    env = forecast_environment
    first = await load(env)
    row = env.features.get_features_as_of(env.run.symbol, AS_OF, ["kline_1m"])[0]
    env.features.write_features(
        [
            Feature(
                row.feature_type,
                row.symbol,
                AS_OF - timedelta(microseconds=1),
                row.data,
                "synthetic:late",
            )
        ]
    )
    env.run = env.runs.save_checkpoint(
        "r1",
        {
            **env.run.checkpoint,
            "base_rate": {"probabilities": {"up": 1}},
            "audit_growing": [1, 2, 3],
        },
        env.run.version,
    )
    actual = await load(env)
    assert actual == first
    assert actual.base_rate.probabilities["neutral"] == 1.0


@pytest.mark.parametrize("field", ["run_id", "as_of"])
async def test_foreign_run_or_new_wall_clock_cannot_be_substituted(
    forecast_environment: ForecastEnvironment,
    field: str,
) -> None:
    env = forecast_environment
    wrong = replace(
        env.run, **{field: "foreign" if field == "run_id" else AS_OF + timedelta(hours=1)}
    )
    with pytest.raises(CoreError):
        await load_forecast_inputs(
            wrong, env.features, env.artifacts, env.cassettes, env.executions
        )


async def test_stale_caller_cannot_read_a_superseded_evidence_checkpoint(
    forecast_environment: ForecastEnvironment,
) -> None:
    env = forecast_environment
    checkpoint = deepcopy(env.run.checkpoint)
    cast(dict[str, JsonValue], checkpoint["evidence_turn"])["end_seq"] = 999
    env.runs.save_checkpoint("r1", checkpoint, env.run.version)
    with pytest.raises(CoreError) as caught:
        await load(env)
    assert caught.value.context["reason"] == "forecast_upstream_checkpoint_changed"


async def test_missing_original_is_not_recreated_from_the_feature_store(
    forecast_environment: ForecastEnvironment,
) -> None:
    env = forecast_environment
    bundle = cast(dict[str, JsonValue], env.run.checkpoint["evidence"])
    item = cast(list[dict[str, JsonValue]], bundle["items"])[0]
    observation = env.artifacts.get_observation(cast(str, item["artifact_observation_id"]))
    assert observation is not None
    path = env.artifacts.directory / observation.content_sha256
    path.unlink()
    with pytest.raises(CoreError):
        await load(env)
    assert not path.exists()


@pytest.mark.parametrize("wrong_stage", [False, True])
async def test_evidence_owner_must_be_completed_and_from_the_evidence_stage(
    forecast_environment: ForecastEnvironment,
    wrong_stage: bool,
) -> None:
    env = forecast_environment
    if not wrong_stage:
        for stage in (ResearchStage.PLAN, ResearchStage.REVIEW, ResearchStage.EVIDENCE):
            env.run = env.runs.transition("r1", stage, env.run.checkpoint, env.run.version)
    owner = env.executions.begin(env.run)
    if not wrong_stage:
        env.run = env.runs.transition(
            "r1", ResearchStage.FORECAST, env.run.checkpoint, env.run.version
        )
    checkpoint = deepcopy(env.run.checkpoint)
    cast(dict[str, JsonValue], checkpoint["evidence_execution"])["attempt_id"] = owner.attempt_id
    env.run = env.runs.save_checkpoint("r1", checkpoint, env.run.version)
    with pytest.raises(CoreError) as caught:
        await load(env)
    assert caught.value.context["reason"] == "evidence_execution_identity_or_owner_mismatch"


async def test_real_completed_owner_from_another_run_is_rejected(
    forecast_environment: ForecastEnvironment,
) -> None:
    env = forecast_environment
    foreign = env.runs.create_run("foreign", env.run.symbol, env.run.horizon, AS_OF)
    for stage in (ResearchStage.PREPARE, ResearchStage.EVIDENCE):
        foreign = env.runs.transition("foreign", stage, {}, foreign.version)
    owner = env.executions.begin(foreign)
    env.executions.complete(owner.attempt_id, ResearchStage.FORECAST, {}, foreign.version)
    checkpoint = deepcopy(env.run.checkpoint)
    cast(dict[str, JsonValue], checkpoint["evidence_execution"])["attempt_id"] = owner.attempt_id
    env.run = env.runs.save_checkpoint("r1", checkpoint, env.run.version)
    with pytest.raises(CoreError) as caught:
        await load(env)
    assert caught.value.context["reason"] == "evidence_execution_identity_or_owner_mismatch"
