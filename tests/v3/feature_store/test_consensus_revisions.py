"""截至时点查询必须重建原件证明，不能以当前共识覆盖历史信息集。"""

import json
import sqlite3
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.consensus_adapter import EconomicConsensusAdapter
from packages.core_v3.feature_store.consensus_models import FEATURE_TYPE, MACRO_SYMBOL
from packages.core_v3.feature_store.consensus_query import read_consensus_as_of
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from tests.v3.feature_store.test_consensus_support import KNOWN, METRIC, RAW, artifacts, query


def test_revisions_and_same_body_receipts_append_without_destroying_prefix(tmp_path: Path) -> None:
    rows = iter([RAW, {**RAW, "Forecast": "3.4%"}, {**RAW, "Forecast": "3.4%"}])
    times = iter([KNOWN, KNOWN + timedelta(seconds=1), KNOWN + timedelta(seconds=2)])
    original = artifacts(tmp_path)
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[next(rows)])),
            headers={"Authorization": "synthetic-secret"},
            trust_env=False,
        ) as client,
    ):
        adapter = EconomicConsensusAdapter(features, original, client, lambda: next(times))
        results = [adapter.collect(query()) for _ in range(3)]
        assert [r.written_count for r in results] == [1, 1, 1]
        first, revised, repeat = [r.observations[0] for r in results]
        assert revised.artifact_observation_id != repeat.artifact_observation_id
        assert results[1].response_sha256 == results[2].response_sha256
    with FeatureStore(tmp_path / "features.db") as features:
        old = read_consensus_as_of(
            features,
            original,
            event_id=first.event_id,
            metric_id=METRIC.metric_id,
            as_of=KNOWN + timedelta(seconds=1),
        )
        latest = read_consensus_as_of(
            features,
            original,
            event_id=first.event_id,
            metric_id=METRIC.metric_id,
            as_of=KNOWN + timedelta(seconds=3),
        )
        assert old == first and latest == repeat
        assert old.consensus is not None and old.consensus.value == "3.2"
        assert latest.consensus is not None and latest.consensus.value == "3.4"
        assert len(features.get_features_as_of(MACRO_SYMBOL, latest.known_at, [FEATURE_TYPE])) == 3


def test_same_time_idempotence_and_conflicting_revision_is_explicit(tmp_path: Path) -> None:
    rows = iter([RAW, RAW, {**RAW, "Forecast": "3.4%"}])
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[next(rows)])),
            headers={"Authorization": "synthetic-secret"},
            trust_env=False,
        ) as client,
    ):
        adapter = EconomicConsensusAdapter(features, artifacts(tmp_path), client, lambda: KNOWN)
        assert adapter.collect(query()).written_count == 1
        assert adapter.collect(query()).written_count == 0
        with pytest.raises(CoreError) as caught:
            adapter.collect(query())
        assert caught.value.code == ErrorCode.REPLAY_MISMATCH
        assert len(features.get_features_as_of(MACRO_SYMBOL, KNOWN, [FEATURE_TYPE])) == 1


def test_latest_pre_release_missing_forecast_must_not_resurrect_older_consensus(tmp_path: Path):
    rows = iter([RAW, {**RAW, "Forecast": ""}])
    times = iter([KNOWN, KNOWN + timedelta(seconds=1)])
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[next(rows)])),
            headers={"Authorization": "synthetic-secret"},
            trust_env=False,
        ) as client,
    ):
        original = artifacts(tmp_path)
        adapter = EconomicConsensusAdapter(features, original, client, lambda: next(times))
        adapter.collect(query())
        adapter.collect(query())
        with pytest.raises(CoreError) as caught:
            read_consensus_as_of(
                features,
                original,
                event_id="synthetic-123",
                metric_id=METRIC.metric_id,
                as_of=KNOWN + timedelta(seconds=2),
            )
        assert caught.value.context["reason"] == "consensus_missing"


def test_forecast_missing_and_post_release_revisions_never_supply_pre_event_consensus(
    tmp_path: Path,
):
    rows = iter([{**RAW, "Forecast": ""}, {**RAW, "Actual": "3.5%"}])
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[next(rows)])),
            headers={"Authorization": "synthetic-secret"},
            trust_env=False,
        ) as client,
    ):
        times = iter([KNOWN, KNOWN + timedelta(seconds=1)])
        adapter = EconomicConsensusAdapter(
            features, artifacts(tmp_path), client, lambda: next(times)
        )
        result = adapter.collect(query())
        assert result.missing_metric_ids == (METRIC.metric_id,)
        adapter.collect(query())
        with pytest.raises(CoreError) as caught:
            read_consensus_as_of(
                features,
                artifacts(tmp_path),
                event_id="synthetic-123",
                metric_id=METRIC.metric_id,
                as_of=KNOWN + timedelta(seconds=2),
            )
        assert caught.value.code == ErrorCode.FEATURE_NOT_FOUND


@pytest.mark.parametrize("kind", ["index", "metric", "hash", "known", "source", "value"])
def test_reader_rejects_feature_corruption_against_full_response(tmp_path: Path, kind: str) -> None:
    db = tmp_path / "features.db"
    with (
        FeatureStore(db) as features,
        httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[RAW])),
            headers={"Authorization": "synthetic-secret"},
            trust_env=False,
        ) as client,
    ):
        EconomicConsensusAdapter(features, artifacts(tmp_path), client, lambda: KNOWN).collect(
            query()
        )
    with sqlite3.connect(db) as connection:
        connection.execute("DROP TRIGGER features_reject_update")
        data = json.loads(connection.execute("SELECT data_json FROM features").fetchone()[0])
        if kind == "index":
            data["row_index"] = 9
        if kind == "metric":
            data["metric"]["unit"] = "K"
        if kind == "hash":
            data["row_sha256"] = "b" * 64
        if kind == "known":
            data["known_at"] = (KNOWN - timedelta(days=1)).isoformat()
        if kind == "source":
            data["source_uri"] = "https://example.com/foreign"
        if kind == "value":
            data["consensus"]["value"] = "9"
        connection.execute("UPDATE features SET data_json = ?", (json.dumps(data),))
    with FeatureStore(db) as features:
        with pytest.raises(CoreError) as caught:
            read_consensus_as_of(
                features,
                artifacts(tmp_path),
                event_id="synthetic-123",
                metric_id=METRIC.metric_id,
                as_of=KNOWN + timedelta(seconds=1),
            )
        assert caught.value.code == ErrorCode.REPLAY_MISMATCH


def test_existing_unrelated_feature_collision_rolls_back_batch_not_success(tmp_path: Path) -> None:
    other = {**RAW, "CalendarId": "second"}
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[RAW, other])),
            headers={"Authorization": "synthetic-secret"},
            trust_env=False,
        ) as client,
    ):
        features.write_features(
            [
                Feature(
                    FEATURE_TYPE, MACRO_SYMBOL, KNOWN, {}, "te:calendar:second:us.cpi.headline.yoy"
                )
            ]
        )
        with pytest.raises(CoreError):
            EconomicConsensusAdapter(features, artifacts(tmp_path), client, lambda: KNOWN).collect(
                query()
            )
        assert len(features.get_features_as_of(MACRO_SYMBOL, KNOWN, [FEATURE_TYPE])) == 1
