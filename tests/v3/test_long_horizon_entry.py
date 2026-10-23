"""公开72h受理与声明的两年历史、72h资金窗口接通，缺历史仍显错。"""

from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api_v3.main import create_app
from apps.worker_v3.market_prepare import MarketPrepareStage
from apps.worker_v3.public_inputs import PublicInputCollector, hourly_start
from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.forecast.base_rate_inputs import load_base_rate_inputs
from packages.core_v3.forecast.base_rate_models import canonical_bytes
from packages.core_v3.forecast.plan_cost_inputs import load_plan_cost_inputs
from packages.core_v3.forecast.plan_cost_models import initial_paper_cost_policy
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.prepared import PreparedInformationSet
from packages.core_v3.research.request_queue import RequestStatus, RequestStore, ResearchRequest
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.state_machine import ResearchStage, ResearchStore

from .test_long_horizon_public_support import TwoYearPublicBackend
from .test_public_inputs_support import NOW, SYMBOL, PublicBackend, candle


@pytest.mark.parametrize("symbol", ["BTC-USDT-PERP", "ETH-USDT-PERP"])
def test_public_long_request_is_durable_idempotent_and_bound_to_horizon(
    db_path: Path,
    symbol: str,
) -> None:
    body = {"request_id": str(uuid4()), "symbol": symbol, "horizon": "72h"}
    with TestClient(create_app(db_path=db_path)) as client:
        response = client.post("/api/v3/research", json=body)
        assert response.status_code == 202
        assert response.json()["horizon"] == "72h" and response.json()["run"] is None
        assert response.json()["report_id"] is None
        assert client.post("/api/v3/research", json=body).status_code == 200
        for horizon in ("4h", "24h"):
            assert (
                client.post("/api/v3/research", json={**body, "horizon": horizon}).status_code
                == 409
            )
    with TestClient(create_app(db_path=db_path)) as reopened:
        assert reopened.get(f"/api/v3/research/{body['request_id']}").json()["horizon"] == "72h"
    request = RequestStore(db_path).claim_next()
    assert request is not None and request.request_id == body["request_id"]
    assert request.horizon == "72h" and request.status is RequestStatus.ACTIVE


def request() -> ResearchRequest:
    return ResearchRequest(str(uuid4()), SYMBOL, "72h", RequestStatus.QUEUED, NOW, NOW, None, None)


async def test_two_year_public_receipts_and_funding_feed_real_prepare(db_path: Path) -> None:
    backend = TwoYearPublicBackend()
    accepted = request()
    artifacts = ArtifactStore(db_path)
    cassettes = CassetteStore(db_path, db_path.parent / "cassettes")
    runs = ResearchStore(db_path)
    with FeatureStore(db_path) as features:
        await PublicInputCollector(features, artifacts, cassettes, backend.transport, lambda: NOW)(
            accepted
        )
        rows = features.get_features_as_of(SYMBOL, NOW, ["kline_1h"])
        assert len(rows) == 730 * 24 + 25
        assert hourly_start(features, SYMBOL, NOW, horizon="72h") == NOW.replace(
            minute=0, second=0, microsecond=0
        )
        funding = features.get_features_as_of(SYMBOL, NOW, ["funding_rate"])
        assert len(funding) == 9
        assert (
            min(row.data["event_time"] for row in funding)
            == (NOW - timedelta(hours=65)).isoformat()
        )
        run = runs.create_run(accepted.request_id, SYMBOL, "72h", NOW + timedelta(seconds=1))
        stage = MarketPrepareStage(
            features, artifacts, initial_paper_cost_policy(NOW - timedelta(seconds=1))
        )
        complete = await ResearchRunner(runs, {ResearchStage.PREPARE: stage}).run_until(
            run.run_id, ResearchStage.PREPARE
        )
        assert complete.stage is ResearchStage.EVIDENCE
        prepared = PreparedInformationSet.model_validate_json(
            canonical_bytes(complete.checkpoint["prepared"])
        )
        assert sum(item.feature_type == "kline_1h" for item in prepared.features) == 72
        assert sum(item.feature_type == "kline_1m" for item in prepared.features) == 240
        training = load_base_rate_inputs(complete, artifacts)
        assert training.config.window_days == 730 and training.config.minimum_matches == 60
        assert len(training.candles) == 730 * 24 + 24
        costs = load_plan_cost_inputs(complete, artifacts)
        assert costs.target_end == run.as_of + timedelta(hours=72)
    assert backend.closed == 1


async def test_one_year_response_cannot_satisfy_declared_two_year_collection(db_path: Path) -> None:
    backend = PublicBackend()
    with FeatureStore(db_path) as features:
        with pytest.raises(CoreError) as error:
            await PublicInputCollector(
                features,
                ArtifactStore(db_path),
                CassetteStore(db_path, db_path.parent / "cassettes"),
                backend.transport,
                lambda: NOW,
            )(request())
        assert error.value.context["reason"] == "hourly_training_coverage_missing"
        assert not features.get_features_as_of(SYMBOL, NOW, ["funding_rate"])
    assert backend.closed == 1


def test_incremental_collection_starts_at_the_first_real_gap(db_path: Path) -> None:
    start = NOW.replace(minute=0, second=0, microsecond=0) - timedelta(days=730, hours=25)
    names = ("open", "high", "low", "close", "volume", "volume_ccy", "volume_quote")
    rows: list[Feature] = []
    for offset in (0, 1, 3):
        opened = start + timedelta(hours=offset)
        raw = candle(opened)
        data = {
            "event_time": opened.isoformat(),
            "raw": raw,
            **dict(zip(names, raw[1:8], strict=True)),
        }
        rows.append(Feature("kline_1h", SYMBOL, NOW, data, f"synthetic:hour:{offset}"))
    with FeatureStore(db_path) as features:
        features.write_features(rows)
        assert hourly_start(features, SYMBOL, NOW, horizon="72h") == start + timedelta(hours=2)
        assert hourly_start(features, SYMBOL, NOW) == NOW.replace(
            minute=0, second=0, microsecond=0
        ) - timedelta(days=365, hours=25)
