"""日期、原件字节和指标覆盖的边界不能伪装为已知共识。"""

import base64
import gzip
import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.consensus_adapter import EconomicConsensusAdapter
from packages.core_v3.feature_store.consensus_auth import ConsensusSafeTransport
from packages.core_v3.feature_store.consensus_models import FEATURE_TYPE, MACRO_SYMBOL
from packages.core_v3.feature_store.consensus_query import read_consensus_as_of
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.cassette import CassetteStore, RecordingTransport, ReplayTransport
from tests.v3.feature_store.test_consensus_support import KNOWN, METRIC, RAW, artifacts, query


def test_historical_row_collected_today_is_not_pre_event_history(tmp_path: Path) -> None:
    original = artifacts(tmp_path)
    raw = {**RAW, "Date": "2026-10-01T13:30:00", "LastUpdate": "2030-01-01T00:00:00"}
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[raw])),
            headers={"Authorization": "synthetic-secret"},
            trust_env=False,
        ) as client,
    ):
        result = EconomicConsensusAdapter(features, original, client, lambda: KNOWN).collect(
            query()
        )
        assert result.observations[0].known_at == KNOWN
        assert result.observations[0].provider_updated_at is None
        assert result.missing_metric_ids == (METRIC.metric_id,)
        with pytest.raises(CoreError):
            read_consensus_as_of(
                features,
                original,
                event_id="synthetic-123",
                metric_id=METRIC.metric_id,
                as_of=KNOWN + timedelta(days=1),
            )


def test_different_reference_periods_and_headline_core_have_distinct_identity(
    tmp_path: Path,
) -> None:
    core = METRIC.model_copy(
        update={
            "metric_id": "us.cpi.core.yoy",
            "ticker": "SYNTHETIC-CORE",
            "event": "Core Inflation Rate YoY",
        }
    )
    rows = [
        RAW,
        {
            **RAW,
            "CalendarId": "next-period",
            "Reference": "Nov",
            "ReferenceDate": "2026-11-30T00:00:00",
            "Forecast": "3.4%",
        },
        {
            **RAW,
            "CalendarId": "core",
            "Ticker": core.ticker,
            "Event": core.event,
            "Forecast": "2.7%",
        },
    ]
    original = artifacts(tmp_path)
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=rows)),
            headers={"Authorization": "synthetic-secret"},
            trust_env=False,
        ) as client,
    ):
        result = EconomicConsensusAdapter(features, original, client, lambda: KNOWN).collect(
            query(METRIC, core)
        )
        assert result.written_count == 3 and result.missing_metric_ids == ()
        seen = [
            read_consensus_as_of(
                features, original, event_id=eid, metric_id=mid, as_of=KNOWN + timedelta(seconds=1)
            )
            for eid, mid in [
                ("synthetic-123", METRIC.metric_id),
                ("next-period", METRIC.metric_id),
                ("core", core.metric_id),
            ]
        ]
        assert [v.consensus.value for v in seen if v.consensus is not None] == ["3.2", "3.4", "2.7"]
        assert len({v.source_id for v in seen}) == 3


def test_modified_original_bytes_cannot_be_hidden_by_cached_feature(tmp_path: Path) -> None:
    original = artifacts(tmp_path)
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[RAW])),
            headers={"Authorization": "synthetic-secret"},
            trust_env=False,
        ) as client,
    ):
        result = EconomicConsensusAdapter(features, original, client, lambda: KNOWN).collect(
            query()
        )
        (original.directory / result.response_sha256).write_bytes(b"changed synthetic bytes")
        with pytest.raises(CoreError) as caught:
            read_consensus_as_of(
                features,
                original,
                event_id="synthetic-123",
                metric_id=METRIC.metric_id,
                as_of=KNOWN + timedelta(seconds=1),
            )
        assert caught.value.code == ErrorCode.REPLAY_MISMATCH


@pytest.mark.parametrize("kind", ["inverted", "nan", "float_forecast", "nan_extension"])
def test_invalid_query_or_json_never_creates_usable_feature(tmp_path: Path, kind: str) -> None:
    request_count = [0]

    def handle(_: httpx.Request) -> httpx.Response:
        request_count[0] += 1
        row = (
            {**RAW, "Forecast": 3.2} if kind == "float_forecast" else {**RAW, "Extra": float("nan")}
        )
        return httpx.Response(200, content=json.dumps([row]).encode())

    checked = query()
    if kind == "inverted":
        checked = checked.model_copy(update={"start": checked.end, "end": checked.start})
    if kind == "nan":
        checked = checked.model_copy(
            update={"metrics": (METRIC.model_copy(update={"unit": float("nan")}),)}
        )
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(handle),
            headers={"Authorization": "synthetic-secret"},
            trust_env=False,
        ) as client,
    ):
        with pytest.raises(CoreError):
            EconomicConsensusAdapter(features, artifacts(tmp_path), client, lambda: KNOWN).collect(
                checked
            )
        assert features.get_features_as_of(MACRO_SYMBOL, KNOWN, [FEATURE_TYPE]) == []
    assert request_count[0] == (0 if kind in {"inverted", "nan"} else 1)


def test_safe_transport_preserves_gzip_wire_bytes_and_replay_materials(tmp_path: Path) -> None:
    body = json.dumps([RAW]).encode()
    compressed = gzip.compress(body, mtime=0)
    cassettes = CassetteStore(tmp_path / "cassette.db", tmp_path / "http")

    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"Content-Encoding": "gzip"}, stream=httpx.ByteStream(compressed)
        )

    with (
        FeatureStore(tmp_path / "live.db") as features,
        httpx.Client(
            transport=RecordingTransport(
                cassettes, "synthetic-gzip", ConsensusSafeTransport(httpx.MockTransport(handle))
            ),
            headers={"Authorization": "synthetic-secret"},
            trust_env=False,
        ) as client,
    ):
        result = EconomicConsensusAdapter(
            features, artifacts(tmp_path, features.db_path), client, lambda: KNOWN
        ).collect(query())
    recorded = cassettes.load("synthetic-gzip", 0)
    assert recorded.response is not None
    assert base64.b64decode(recorded.response.body_b64) == compressed
    with (
        FeatureStore(tmp_path / "replay.db") as features,
        httpx.Client(
            transport=ReplayTransport(cassettes, "synthetic-gzip"),
            trust_env=False,
        ) as client,
    ):
        replayed = EconomicConsensusAdapter(
            features, artifacts(tmp_path, features.db_path), client, lambda: KNOWN, replay=True
        ).collect(query())
        assert replayed == result
