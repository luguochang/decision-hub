"""期限决定事前采集窗口，24h 仍保留全年训练与分钟收取。"""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from apps.worker_v3.public_inputs import PublicInputCollector, hourly_start
from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.request_queue import RequestStore

from .test_public_inputs_support import NOW, SYMBOL, PublicBackend


async def test_24h_collects_real_window_without_reusing_4h_as_the_target(db_path: Path) -> None:
    backend = PublicBackend()
    request, _ = RequestStore(db_path).enqueue(str(uuid4()), SYMBOL, "24h")
    with FeatureStore(db_path) as features:
        collector = PublicInputCollector(
            features,
            ArtifactStore(db_path),
            CassetteStore(db_path, db_path.parent / "cassettes"),
            backend.transport,
            lambda: NOW,
        )
        assert hourly_start(features, SYMBOL, NOW, horizon="24h") == NOW.replace(
            minute=0, second=0, microsecond=0
        ) - timedelta(days=365, hours=25)
        await collector(request)
        assert len(features.get_features_as_of(SYMBOL, NOW, ["kline_1h"])) == 8785
        minutes = [item for item in backend.requests if item.url.params.get("bar") == "1m"]
        assert len(minutes) == 16  # 24h 分页和固定一次最新2min窗口。
        assert backend.closed == 1
        backend.requests.clear()
        with pytest.raises(CoreError) as error:
            await collector(replace(request, horizon="72h"))
        assert error.value.context["reason"] == "unsupported_runtime_horizon"
        assert not backend.requests and backend.closed == 1


def test_private_hourly_start_uses_versioned_training_window(db_path: Path) -> None:
    with FeatureStore(db_path) as features:
        end = NOW.replace(minute=0, second=0, microsecond=0)
        assert hourly_start(features, SYMBOL, NOW, horizon="72h") == end - timedelta(
            days=730, hours=25
        )
