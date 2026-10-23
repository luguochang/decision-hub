"""所有成本在合成研究创建前可用，经真实 PREPARE 冻结后再运行原生会话。"""

from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.feature_store.funding_adapter import funding_data, funding_source_id
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.forecast.base_rate_inputs import BaseRateFreezer
from packages.core_v3.forecast.base_rate_models import HourlyCandle
from packages.core_v3.forecast.plan_cost_inputs import PlanCostFreezer
from packages.core_v3.forecast.plan_cost_models import initial_paper_cost_policy
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.dsh_session import DshSessionManager
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.stage_evidence import EvidenceStage
from packages.core_v3.research.stage_prepare import PrepareStage
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchStore

from ..research.test_evidence import NativeConnection
from ..research.test_forecast_support import ForecastHarness, make_harness
from .test_base_rate import AS_OF
from .test_base_rate_inputs import seed
from .test_inputs import ForecastEnvironment


def seed_costs(features: FeatureStore, rate: str = "0.001", late_seconds: int = -1) -> None:
    raw: dict[str, JsonValue] = {
        "instType": "SWAP",
        "instId": "BTC-USDT-SWAP",
        "fundingRate": rate,
        "fundingTime": str(int((AS_OF + timedelta(hours=1)).timestamp() * 1000)),
        "nextFundingTime": str(int((AS_OF + timedelta(hours=2)).timestamp() * 1000)),
        "ts": str(int((AS_OF - timedelta(seconds=2)).timestamp() * 1000)),
    }
    features.write_features(
        [
            Feature(
                "funding_quote",
                "BTC-USDT-PERP",
                AS_OF + timedelta(seconds=late_seconds),
                funding_data("BTC-USDT-PERP", raw),
                funding_source_id("BTC-USDT-PERP", raw),
            )
        ]
    )


def seed_market(
    features: FeatureStore, hourly_candles: tuple[HourlyCandle, ...] | None = None
) -> None:
    seed(features, hourly_candles)
    opened = AS_OF.replace(second=0, microsecond=0) - timedelta(minutes=2)
    data = {
        "text": "alpha beta gamma delta",
        "event_time": opened.isoformat(),
        "open": "123.4500",
        "high": "123.4500",
        "low": "123.4500",
        "close": "123.4500",
        "volume": "1",
        "volume_ccy": "1",
        "volume_quote": "123.4500",
        "raw": [str(int(opened.timestamp() * 1000)), *("123.4500",) * 4, "1", "1", "123.4500", "1"],
    }
    features.write_features(
        [
            Feature(kind, "BTC-USDT-PERP", AS_OF - timedelta(seconds=1), data, f"synthetic:{index}")
            for index, kind in enumerate(("kline_1m", "funding_rate", "oi"))
        ]
    )


@pytest.fixture
async def plan_harness(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
    cassette: CassetteStore,
) -> ForecastHarness:
    seed_market(feature_store)
    seed_costs(feature_store)
    runs = ResearchStore(db_path)
    runs.create_run("r1", "BTC-USDT-PERP", "4h", AS_OF)
    artifacts, logs = ArtifactStore(db_path, tmp_path / "originals"), SessionLogStore(db_path)
    base = BaseRateFreezer(feature_store, artifacts)
    cost = PlanCostFreezer(
        feature_store, artifacts, initial_paper_cost_policy(AS_OF - timedelta(seconds=5))
    )

    def freeze(context: StageContext) -> None:
        base(context)
        cost(context)

    connection = NativeConnection()
    connection.observer = runs
    evidence = EvidenceStage(
        DshSessionManager(connection),
        feature_store,
        artifacts,
        logs,
        cassette,
        tmp_path,
    )
    runner = ResearchRunner(
        runs,
        {
            ResearchStage.PREPARE: PrepareStage(feature_store, extra_freezer=freeze),
            ResearchStage.EVIDENCE: evidence,
        },
    )
    run = await runner.run_until("r1", ResearchStage.EVIDENCE)
    connection.offline = True
    env = ForecastEnvironment(
        feature_store,
        runs,
        artifacts,
        cassette,
        logs,
        runner.executions,
        connection,
        run,
        runner,
    )
    return make_harness(env, tmp_path)
