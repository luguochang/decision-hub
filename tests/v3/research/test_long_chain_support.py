"""长周期纵向使用真实临时存储和合成原生事件，禁止网络或付费。"""

from datetime import timedelta
from pathlib import Path
from typing import cast

import pytest

from apps.worker_v3.market_prepare import MarketPrepareStage
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.forecast.base_rate_models import HourlyCandle
from packages.core_v3.forecast.plan_cost_models import initial_paper_cost_policy
from packages.core_v3.horizons import Horizon
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.dsh_session import DshSessionManager
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.stage_evidence import EvidenceStage
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchStore

from ..forecast.test_base_rate import AS_OF as BASE_AS_OF
from ..forecast.test_base_rate import candles
from ..forecast.test_inputs import ForecastEnvironment
from ..forecast.test_plan_inputs_support import seed_costs, seed_market
from .test_evidence import NativeConnection
from .test_forecast_support import ForecastHarness, make_harness

AS_OF = BASE_AS_OF + timedelta(seconds=30)


def seed_latest_minute(features: FeatureStore) -> None:
    previous = features.get_features_as_of("BTC-USDT-PERP", AS_OF, ["kline_1m"])[0]
    opened = AS_OF.replace(second=0, microsecond=0) - timedelta(minutes=1)
    raw = cast(list[str], previous.data["raw"])
    data: dict[str, JsonValue] = {
        **previous.data,
        "event_time": opened.isoformat(),
        "raw": [str(int(opened.timestamp() * 1000)), *raw[1:]],
    }
    features.write_features(
        [
            Feature(
                "kline_1m",
                previous.symbol,
                AS_OF - timedelta(seconds=1),
                data,
                "synthetic:latest-minute",
            )
        ]
    )


def seed_web(features: FeatureStore, artifacts: ArtifactStore) -> None:
    known = AS_OF - timedelta(seconds=1)
    uri, source = "https://example.test/synthetic-long-window", "synthetic:web"
    original = artifacts.put(
        b"synthetic long-window public material",
        source_id=source,
        source_uri=uri,
        known_at=known,
        media_type="text/plain; charset=utf-8",
    )
    features.write_features(
        [
            Feature(
                "web_search",
                "BTC-USDT-PERP",
                known,
                {"url": uri, "artifact_observation_id": original.observation_id},
                source,
            )
        ]
    )


async def make_long_chain(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
    cassette: CassetteStore,
    *,
    horizon: Horizon = "24h",
    candle_count: int = 1700,
    extra_features: tuple[Feature, ...] = (),
    hourly_candles: tuple[HourlyCandle, ...] | None = None,
) -> ForecastHarness:
    seed_market(feature_store, candles(candle_count) if hourly_candles is None else hourly_candles)
    seed_latest_minute(feature_store)
    seed_costs(feature_store)
    if extra_features:
        feature_store.write_features(list(extra_features))
    runs = ResearchStore(db_path)
    runs.create_run("r1", "BTC-USDT-PERP", horizon, AS_OF)
    artifacts = ArtifactStore(db_path, tmp_path / "originals")
    seed_web(feature_store, artifacts)
    logs = SessionLogStore(db_path)
    connection = NativeConnection()
    connection.observer = runs
    evidence = EvidenceStage(
        DshSessionManager(connection), feature_store, artifacts, logs, cassette, tmp_path
    )
    runner = ResearchRunner(
        runs,
        {
            ResearchStage.PREPARE: MarketPrepareStage(
                feature_store, artifacts, initial_paper_cost_policy(AS_OF - timedelta(seconds=5))
            ),
            ResearchStage.EVIDENCE: evidence,
        },
    )
    run = await runner.run_until("r1", ResearchStage.EVIDENCE)
    connection.offline = True
    env = ForecastEnvironment(
        feature_store, runs, artifacts, cassette, logs, runner.executions, connection, run, runner
    )
    return make_harness(env, tmp_path)


@pytest.fixture
async def long_chain(
    feature_store: FeatureStore, db_path: Path, tmp_path: Path, cassette: CassetteStore
) -> ForecastHarness:
    return await make_long_chain(feature_store, db_path, tmp_path, cassette)
