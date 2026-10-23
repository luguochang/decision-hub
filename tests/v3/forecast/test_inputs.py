"""真实临时库、冻结训练清单及合成原生录制组成可核验预测输入。"""

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.forecast.base_rate_inputs import BaseRateFreezer
from packages.core_v3.forecast.inputs import load_forecast_inputs
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.dsh_session import DshSessionManager
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.stage_evidence import EvidenceStage
from packages.core_v3.research.stage_prepare import PrepareStage
from packages.core_v3.research.state_machine import ResearchRun, ResearchStage, ResearchStore

from ..research.test_evidence import NativeConnection
from .test_base_rate import AS_OF
from .test_base_rate_inputs import seed


@dataclass
class ForecastEnvironment:
    features: FeatureStore
    runs: ResearchStore
    artifacts: ArtifactStore
    cassettes: CassetteStore
    logs: SessionLogStore
    executions: ExecutionStore
    connection: NativeConnection
    run: ResearchRun
    runner: ResearchRunner


@pytest.fixture
async def forecast_environment(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
    cassette: CassetteStore,
) -> ForecastEnvironment:
    seed(feature_store)
    opened = AS_OF.replace(second=0, microsecond=0) - timedelta(minutes=2)
    feature_store.write_features(
        [
            Feature(
                kind,
                "BTC-USDT-PERP",
                AS_OF - timedelta(seconds=1),
                {
                    "text": "alpha beta gamma delta",
                    "event_time": opened.isoformat(),
                    "open": "123.4500",
                    "high": "123.4500",
                    "low": "123.4500",
                    "close": "123.4500",
                    "volume": "1",
                    "volume_ccy": "1",
                    "volume_quote": "123.4500",
                    "raw": [
                        str(int(opened.timestamp() * 1000)),
                        *("123.4500",) * 4,
                        "1",
                        "1",
                        "123.4500",
                        "1",
                    ],
                },
                f"synthetic:{index}",
            )
            for index, kind in enumerate(("kline_1m", "funding_rate", "oi"))
        ]
    )
    runs = ResearchStore(db_path)
    runs.create_run("r1", "BTC-USDT-PERP", "4h", AS_OF)
    artifacts, logs = ArtifactStore(db_path, tmp_path / "originals"), SessionLogStore(db_path)
    connection = NativeConnection()
    connection.observer = runs
    stage = EvidenceStage(
        DshSessionManager(connection), feature_store, artifacts, logs, cassette, tmp_path
    )
    runner = ResearchRunner(
        runs,
        {
            ResearchStage.PREPARE: PrepareStage(
                feature_store, extra_freezer=BaseRateFreezer(feature_store, artifacts)
            ),
            ResearchStage.EVIDENCE: stage,
        },
    )
    run = await runner.run_until("r1", ResearchStage.EVIDENCE)
    connection.offline = True
    return ForecastEnvironment(
        feature_store, runs, artifacts, cassette, logs, runner.executions, connection, run, runner
    )


async def test_loader_reconstructs_real_evidence_and_recomputes_frozen_training(
    forecast_environment: ForecastEnvironment,
) -> None:
    env = forecast_environment
    calls = list(env.connection.calls)
    loaded = await load_forecast_inputs(
        env.run, env.features, env.artifacts, env.cassettes, env.executions, session_logs=env.logs
    )
    assert loaded.run_id == "r1" and loaded.as_of == AS_OF
    assert loaded.target_end == AS_OF + timedelta(hours=4)
    assert loaded.reference_price == "123.4500"
    assert loaded.reference_at == AS_OF - timedelta(minutes=1)
    assert loaded.reference_at <= loaded.reference_known_at < AS_OF
    assert loaded.reference_source_id == "synthetic:0"
    assert len(loaded.evidence.items) == 4 and loaded.base_rate.matched_count >= 60
    assert loaded.base_rate.calibrated is False
    assert loaded.input_manifest["base_rate_result_sha256"]
    assert env.connection.calls == calls
