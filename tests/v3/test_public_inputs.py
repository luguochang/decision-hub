"""真实临时 FeatureStore 与录制 HTTP；首采全年、再次只补尾部。"""

import sqlite3
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from apps.worker_v3.public_inputs import PublicInputCollector, hourly_start
from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore, ReplayTransport
from packages.core_v3.research.request_queue import RequestStore

from .test_public_inputs_support import NOW, SYMBOL, PublicBackend


async def test_bootstrap_and_second_request_never_redownload_complete_history(
    db_path: Path,
) -> None:
    backend = PublicBackend()
    cassette = CassetteStore(db_path, db_path.parent / "cassettes")
    artifacts = ArtifactStore(db_path, db_path.parent / "artifacts")
    request, _ = RequestStore(db_path).enqueue(str(uuid4()), SYMBOL, "4h")
    with FeatureStore(db_path) as features:
        now = NOW
        collector = PublicInputCollector(
            features, artifacts, cassette, backend.transport, lambda: now
        )
        assert hourly_start(features, SYMBOL, NOW) == NOW.replace(
            minute=0, second=0, microsecond=0
        ) - timedelta(days=365, hours=25)
        await collector(request)
        rows = features.get_features_as_of(SYMBOL, NOW, ["kline_1h"])
        assert len(rows) == 8785
        assert {row.known_at for row in rows} == {NOW}
        assert hourly_start(features, SYMBOL, NOW) == NOW.replace(minute=0, second=0, microsecond=0)
        first_hourly = sum(item.url.params.get("bar") == "1H" for item in backend.requests)
        second, _ = RequestStore(db_path).enqueue(str(uuid4()), SYMBOL, "4h")
        now += timedelta(seconds=1)
        await collector(second)
        assert sum(item.url.params.get("bar") == "1H" for item in backend.requests) == first_hourly
        assert backend.closed == 2
        assert features.get_features_as_of(SYMBOL, NOW, ["web_search"])
    with closing(sqlite3.connect(db_path)) as db:
        identifiers = [row[0] for row in db.execute("SELECT DISTINCT cassette_id FROM cassettes")]
    assert len(identifiers) == 2
    assert any(request.request_id in value for value in identifiers)
    assert any(second.request_id in value for value in identifiers)
    replay = ReplayTransport(
        cassette, next(value for value in identifiers if request.request_id in value)
    )
    with httpx.Client(transport=replay) as client:
        assert client.send(backend.requests[0]).status_code == 200


@pytest.mark.parametrize(
    "failure", ["/api/v5/market/history-candles", "/api/v5/public/funding-rate", "missing-minute"]
)
async def test_failed_collection_leaves_real_cassette_and_cannot_use_old_cache(
    db_path: Path, failure: str
) -> None:
    backend = PublicBackend(failure=failure, empty_minute=failure == "missing-minute")
    cassette = CassetteStore(db_path, db_path.parent / "cassettes")
    request, _ = RequestStore(db_path).enqueue(str(uuid4()), SYMBOL, "4h")
    with FeatureStore(db_path) as features:
        collector = PublicInputCollector(
            features,
            ArtifactStore(db_path, db_path.parent / "artifacts"),
            cassette,
            backend.transport,
            lambda: NOW,
        )
        with pytest.raises(CoreError):
            await collector(request)
    with closing(sqlite3.connect(db_path)) as db:
        count = db.execute(
            "SELECT COUNT(*) FROM cassettes WHERE cassette_id LIKE ?",
            (f"public-inputs:{request.request_id}:%",),
        ).fetchone()[0]
    assert count > 0 and backend.closed == 1


async def test_fresh_empty_funding_cannot_be_replaced_by_yesterdays_success(db_path: Path) -> None:
    backend = PublicBackend()
    cassette = CassetteStore(db_path, db_path.parent / "cassettes")
    first, _ = RequestStore(db_path).enqueue(str(uuid4()), SYMBOL, "4h")
    now = NOW
    with FeatureStore(db_path) as features:
        collector = PublicInputCollector(
            features,
            ArtifactStore(db_path, db_path.parent / "artifacts"),
            cassette,
            backend.transport,
            lambda: now,
        )
        await collector(first)
        backend.empty_funding = True
        now += timedelta(seconds=1)
        second, _ = RequestStore(db_path).enqueue(str(uuid4()), SYMBOL, "4h")
        with pytest.raises(CoreError) as caught:
            await collector(second)
        assert caught.value.context["reason"] == "fresh_public_input_missing"


async def test_existing_complete_year_only_collects_one_new_hour(db_path: Path) -> None:
    backend = PublicBackend()
    cassette = CassetteStore(db_path, db_path.parent / "cassettes")
    first, _ = RequestStore(db_path).enqueue(str(uuid4()), SYMBOL, "4h")
    with FeatureStore(db_path) as features:
        collector = PublicInputCollector(
            features,
            ArtifactStore(db_path, db_path.parent / "artifacts"),
            cassette,
            backend.transport,
            lambda: backend.now,
        )
        await collector(first)
        backend.requests.clear()
        backend.now += timedelta(hours=1)
        second, _ = RequestStore(db_path).enqueue(str(uuid4()), SYMBOL, "4h")
        await collector(second)
        hourly = [item for item in backend.requests if item.url.params.get("bar") == "1H"]
        assert len(hourly) == 1
        assert len(features.get_features_as_of(SYMBOL, backend.now, ["kline_1h"])) == 8786


@pytest.mark.parametrize("stale", ["stale_funding", "stale_minute"])
async def test_fresh_nonempty_but_outside_window_cannot_use_prior_valid_cache(
    db_path: Path,
    stale: str,
) -> None:
    backend = PublicBackend()
    cassette = CassetteStore(db_path, db_path.parent / "cassettes")
    first, _ = RequestStore(db_path).enqueue(str(uuid4()), SYMBOL, "4h")
    now = NOW
    with FeatureStore(db_path) as features:
        collector = PublicInputCollector(
            features,
            ArtifactStore(db_path, db_path.parent / "artifacts"),
            cassette,
            backend.transport,
            lambda: now,
        )
        await collector(first)
        setattr(backend, stale, True)
        now += timedelta(seconds=1)
        second, _ = RequestStore(db_path).enqueue(str(uuid4()), SYMBOL, "4h")
        with pytest.raises(CoreError) as caught:
            await collector(second)
        assert caught.value.context["reason"] == "fresh_public_input_missing"
