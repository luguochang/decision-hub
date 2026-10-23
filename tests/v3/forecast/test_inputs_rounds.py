"""恢复段、旧证据及真实引用行情必须逐项绑定当前完整证明。"""

from copy import deepcopy
from datetime import timedelta
from typing import cast

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.storage import Feature
from packages.core_v3.forecast.inputs import load_forecast_inputs
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from .test_base_rate import AS_OF
from .test_inputs import ForecastEnvironment
from .test_inputs import forecast_environment as forecast_environment


def new_round(env: ForecastEnvironment) -> None:
    for stage in (ResearchStage.PLAN, ResearchStage.REVIEW, ResearchStage.EVIDENCE):
        env.run = env.runs.transition("r1", stage, env.run.checkpoint, env.run.version)
    env.connection.offline = False


async def include_feature(env: ForecastEnvironment, feature: Feature) -> None:
    new_round(env)
    env.features.write_features([feature])
    checkpoint = deepcopy(env.run.checkpoint)
    prepared = cast(dict[str, JsonValue], checkpoint["prepared"])
    cast(list[JsonValue], prepared["features"]).append(
        {
            "feature_type": feature.feature_type,
            "symbol": feature.symbol,
            "known_at": feature.known_at.isoformat().replace("+00:00", "Z"),
            "data": feature.data,
            "source_id": feature.source_id,
        }
    )
    env.run = env.runs.save_checkpoint("r1", checkpoint, env.run.version)
    env.run = await env.runner.run_until("r1", ResearchStage.EVIDENCE)
    env.connection.offline = True


async def test_observed_recovery_segment_retains_intent_baseline_and_native_proof(
    forecast_environment: ForecastEnvironment,
) -> None:
    env = forecast_environment
    new_round(env)
    for index in (4, 5):
        env.connection.history.append(
            {
                "type": "event",
                "event": {"type": "session/status", "seq": index, "time": 0, "data": {}},
            }
        )
    env.connection.fail_prompt = True
    with pytest.raises(CoreError):
        await env.runner.run_until("r1", ResearchStage.EVIDENCE)
    assert env.connection.pending is not None
    env.connection.emit(env.connection.pending)
    env.connection.fail_prompt = False
    env.run = await env.runner.resume_failed("r1", ResearchStage.EVIDENCE)
    execution = cast(dict[str, JsonValue], env.run.checkpoint["evidence_execution"])
    assert execution["send"] is False
    intent = cast(dict[str, JsonValue], execution["intent"])
    assert intent["baseline"] == 3
    env.connection.offline = True
    loaded = await load_forecast_inputs(
        env.run, env.features, env.artifacts, env.cassettes, env.executions, session_logs=env.logs
    )
    assert loaded.evidence.request_id == env.connection.pending
    assert loaded.input_manifest["evidence_cassette_id"] == execution["cassette_id"]


async def test_old_bundle_cannot_replace_the_current_completed_execution(
    forecast_environment: ForecastEnvironment,
) -> None:
    env = forecast_environment
    old = env.run.checkpoint["evidence"]
    new_round(env)
    env.run = await env.runner.run_until("r1", ResearchStage.EVIDENCE)
    env.run = env.runs.save_checkpoint(
        "r1", {**env.run.checkpoint, "evidence": old}, env.run.version
    )
    with pytest.raises(CoreError):
        await load_forecast_inputs(
            env.run, env.features, env.artifacts, env.cassettes, env.executions
        )


@pytest.mark.parametrize("media_type", ["text/plain; charset=utf-8", "application/json"])
async def test_web_original_must_follow_the_collector_media_contract(
    forecast_environment: ForecastEnvironment,
    media_type: str,
) -> None:
    env = forecast_environment
    source, url, known = (
        "synthetic:web",
        "https://example.test/source",
        AS_OF - timedelta(seconds=1),
    )
    observation = env.artifacts.put(
        b"alpha beta gamma delta",
        source_id=source,
        source_uri=url,
        known_at=known,
        media_type=media_type,
    )
    feature = Feature(
        "web_search",
        env.run.symbol,
        known,
        {"url": url, "artifact_observation_id": observation.observation_id},
        source,
    )
    await include_feature(env, feature)
    if media_type == "application/json":
        with pytest.raises(CoreError):
            await load_forecast_inputs(
                env.run, env.features, env.artifacts, env.cassettes, env.executions
            )
    else:
        loaded = await load_forecast_inputs(
            env.run, env.features, env.artifacts, env.cassettes, env.executions
        )
        assert observation.observation_id in cast(
            list[str], loaded.input_manifest["source_observation_ids"]
        )


async def test_same_time_conflicting_prices_are_not_silently_selected(
    forecast_environment: ForecastEnvironment,
) -> None:
    env = forecast_environment
    row = env.features.get_features_as_of(env.run.symbol, AS_OF, ["kline_1m"])[0]
    data = deepcopy(row.data)
    data.update(high="124", close="124")
    raw = cast(list[str], data["raw"])
    raw[2] = raw[4] = "124"
    await include_feature(
        env, Feature("kline_1m", row.symbol, row.known_at, data, "synthetic:conflicting-price")
    )
    with pytest.raises(CoreError) as caught:
        await load_forecast_inputs(
            env.run, env.features, env.artifacts, env.cassettes, env.executions
        )
    assert caught.value.context["reason"] == "reference_original_ambiguous"


async def test_same_time_identical_candle_from_another_source_is_not_a_price_conflict(
    forecast_environment: ForecastEnvironment,
) -> None:
    env = forecast_environment
    row = env.features.get_features_as_of(env.run.symbol, AS_OF, ["kline_1m"])[0]
    await include_feature(
        env, Feature(row.feature_type, row.symbol, row.known_at, row.data, "synthetic:same-price")
    )
    loaded = await load_forecast_inputs(
        env.run, env.features, env.artifacts, env.cassettes, env.executions
    )
    assert loaded.reference_price == "123.4500"


@pytest.mark.parametrize(
    "damage", ["price", "before_close", "unconfirmed", "raw_time", "nonfinite"]
)
async def test_real_frozen_minute_original_must_have_consistent_price_and_complete_time(
    forecast_environment: ForecastEnvironment,
    damage: str,
) -> None:
    env = forecast_environment
    row = env.features.get_features_as_of(env.run.symbol, AS_OF, ["kline_1m"])[0]
    data = deepcopy(row.data)
    raw = cast(list[str], data["raw"])
    if damage == "price":
        data["close"] = "999"
    elif damage == "before_close":
        opened = AS_OF - timedelta(minutes=1)
        data["event_time"] = opened.isoformat()
        raw[0] = str(int(opened.timestamp() * 1000))
    elif damage == "unconfirmed":
        raw[-1] = "0"
    elif damage == "raw_time":
        raw[0] = "1"
    else:
        data["close"] = raw[4] = "NaN"
    await include_feature(
        env, Feature(row.feature_type, row.symbol, row.known_at, data, "synthetic:invalid-minute")
    )
    with pytest.raises(CoreError):
        await load_forecast_inputs(
            env.run, env.features, env.artifacts, env.cassettes, env.executions
        )


async def test_later_receipt_of_older_candle_does_not_replace_latest_market_reference(
    forecast_environment: ForecastEnvironment,
) -> None:
    env = forecast_environment
    row = env.features.get_features_as_of(env.run.symbol, AS_OF, ["kline_1m"])[0]
    data = deepcopy(row.data)
    opened = AS_OF - timedelta(minutes=3)
    data["event_time"] = opened.isoformat()
    for key in ("open", "high", "low", "close"):
        data[key] = "500"
    data["raw"] = [str(int(opened.timestamp() * 1000)), *("500",) * 4, "1", "1", "123.4500", "1"]
    await include_feature(
        env,
        Feature(
            row.feature_type,
            row.symbol,
            AS_OF - timedelta(microseconds=1),
            data,
            "synthetic:older-price",
        ),
    )
    loaded = await load_forecast_inputs(
        env.run, env.features, env.artifacts, env.cassettes, env.executions
    )
    assert loaded.reference_price == "123.4500"
    assert loaded.reference_at == AS_OF - timedelta(minutes=1)


@pytest.mark.parametrize("whole_checkpoint", [False, True])
async def test_entire_old_business_snapshot_cannot_roll_back_a_new_completed_evidence_round(
    forecast_environment: ForecastEnvironment,
    whole_checkpoint: bool,
) -> None:
    env = forecast_environment
    old = deepcopy(env.run.checkpoint)
    new_round(env)
    env.run = await env.runner.run_until("r1", ResearchStage.EVIDENCE)
    current = cast(dict[str, JsonValue], env.run.checkpoint["evidence"])
    old_bundle = cast(dict[str, JsonValue], old["evidence"])
    assert current["request_id"] != old_bundle["request_id"]
    checkpoint = (
        old
        if whole_checkpoint
        else {
            **env.run.checkpoint,
            **{
                key: old[key]
                for key in (
                    "prepared",
                    "evidence",
                    "evidence_execution",
                    "evidence_turn",
                    "evidence_session",
                    "base_rate_inputs",
                )
            },
        }
    )
    env.run = env.runs.save_checkpoint("r1", checkpoint, env.run.version)
    before = env.run
    with pytest.raises(CoreError) as caught:
        await load_forecast_inputs(
            env.run, env.features, env.artifacts, env.cassettes, env.executions
        )
    assert caught.value.context["reason"] == "evidence_owner_not_current"
    assert env.runs.get_run("r1") == before
