"""正式 wrapper 按期限冻结；恢复不能查询晚到原件或重新配置训练。"""

import json
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from apps.worker_v3.market_prepare import MarketPrepareStage
from apps.worker_v3.public_inputs import PublicInputCollector
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.base_rate_inputs import load_base_rate_inputs
from packages.core_v3.forecast.plan_cost_models import initial_paper_cost_policy
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.prepared import PreparedInformationSet
from packages.core_v3.research.request_queue import RequestStore
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.state_machine import ResearchStage, ResearchStore

from .research.test_model_turn_support import SimulatedCrash
from .test_market_runtime_prepare_resume import CrashAfterFreeze
from .test_public_inputs_support import NOW, SYMBOL, PublicBackend


async def test_long_prepare_freezes_market_hours_separately_and_restores_without_feature_reads(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = PublicBackend()
    request, _ = RequestStore(db_path).enqueue(str(uuid4()), SYMBOL, "24h")
    artifacts, cassettes, runs = (
        ArtifactStore(db_path),
        CassetteStore(db_path, db_path.parent / "cassettes"),
        ResearchStore(db_path),
    )
    with FeatureStore(db_path) as features:
        await PublicInputCollector(features, artifacts, cassettes, backend.transport, lambda: NOW)(
            request
        )
        run = runs.create_run(request.request_id, SYMBOL, "24h", NOW + timedelta(seconds=1))
        policy = initial_paper_cost_policy(NOW - timedelta(seconds=1))
        original = MarketPrepareStage(features, artifacts, policy)
        runner = ResearchRunner(runs, {ResearchStage.PREPARE: CrashAfterFreeze(original)})
        with pytest.raises(SimulatedCrash):
            await runner.run_until(run.run_id, ResearchStage.PREPARE)
        frozen = runs.get_run(run.run_id)
        assert frozen is not None
        prepared = PreparedInformationSet.model_validate_json(
            json.dumps(frozen.checkpoint["prepared"])
        )
        assert len([item for item in prepared.features if item.feature_type == "kline_1h"]) == 24
        assert len([item for item in prepared.features if item.feature_type == "kline_1m"]) == 240
        training = load_base_rate_inputs(frozen, artifacts)
        assert training.config.horizon_hours == 24 and len(training.candles) == 8784

        def forbidden(*_: object, **__: object) -> None:
            raise AssertionError("恢复不得重新查询 FeatureStore")

        monkeypatch.setattr(FeatureStore, "get_features_as_of", forbidden)
        runner.handlers[ResearchStage.PREPARE] = MarketPrepareStage(
            features, artifacts, policy.model_copy(update={"version": 2})
        )
        restored = await runner.run_until(run.run_id, ResearchStage.PREPARE)
        assert restored.stage is ResearchStage.EVIDENCE
        assert restored.checkpoint == frozen.checkpoint
