"""共享 fixture 使用真实临时存储，所有行情与 HTTP 内容均为合成测试样本。"""

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import cast

import httpx
import pytest

from packages.core_v3.feature_store.storage import DEFAULT_DB_PATH, Feature, FeatureStore
from packages.core_v3.research.cassette import CassetteStore, RecordingTransport, ReplayTransport
from packages.core_v3.research.state_machine import ResearchStage, ResearchState, ResearchStore

DSH_URL = "http://127.0.0.1:3097/api/session/create"
DSH_REQUEST = {
    "type": "client-request",
    "rpcId": "synthetic-rpc",
    "method": "session/create",
    "payload": {
        "args": {
            "request": {"workspaceId": "synthetic-workspace", "agentPreset": "decision-hub-v3"}
        }
    },
}
DSH_RESPONSE_BODY = (
    b'{"type":"server-response","rpcId":"synthetic-rpc",'
    b'"result":{"ok":true,"value":{"sessionId":"synthetic-session"}}}'
)


def test_shared_db_initializes_domain_schemas_only_under_tmp_path(
    db: sqlite3.Connection,
    db_path: Path,
    tmp_path: Path,
    feature_store: FeatureStore,
    research_store: ResearchStore,
    cassette: CassetteStore,
) -> None:
    database_rows = cast(list[tuple[int, str, str]], db.execute("PRAGMA database_list").fetchall())
    assert Path(database_rows[0][2]).resolve() == db_path.resolve()
    assert db_path.is_relative_to(tmp_path)
    assert db_path.resolve() != DEFAULT_DB_PATH.resolve()
    assert feature_store.db_path == research_store.db_path == cassette.db_path == db_path.resolve()
    assert cassette.directory.is_relative_to(tmp_path)
    table_rows = cast(
        list[tuple[str]],
        db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall(),
    )
    assert {row[0] for row in table_rows} == {"features", "research_runs", "cassettes"}


def test_time_and_feature_fixtures_are_explicit_utc_synthetic_samples(
    as_of: datetime, sample_feature: Feature
) -> None:
    assert as_of.tzinfo is UTC
    assert as_of.utcoffset() == timedelta(0)
    assert sample_feature.known_at.tzinfo is UTC
    assert sample_feature.known_at < as_of
    assert sample_feature.source_id.startswith("synthetic:")
    assert sample_feature.data == {"close": "123.4500", "synthetic": True}
    assert Decimal(sample_feature.data["close"]) == Decimal("123.4500")


def test_feature_store_fixture_filters_future_rows_and_keeps_decimal_text(
    feature_store: FeatureStore, sample_feature: Feature, as_of: datetime
) -> None:
    future = replace(
        sample_feature,
        known_at=as_of + timedelta(minutes=1),
        source_id="synthetic:fixture:future",
    )
    assert feature_store.write_features([future, sample_feature]) == 2
    visible = feature_store.get_features_as_of(
        sample_feature.symbol, as_of, [sample_feature.feature_type]
    )
    assert visible == [sample_feature]
    assert visible[0].data["close"] == "123.4500"


def test_domain_fixtures_share_rows_and_replay_mock_dsh_without_network(
    db: sqlite3.Connection,
    feature_store: FeatureStore,
    research_store: ResearchStore,
    cassette: CassetteStore,
    sample_feature: Feature,
    as_of: datetime,
) -> None:
    feature_store.write_features([sample_feature])
    run = research_store.create_run("synthetic-run", sample_feature.symbol, "4h", as_of)
    run = research_store.transition(
        run.run_id,
        ResearchStage.PREPARE,
        {"source_id": sample_feature.source_id, "cassette_id": "synthetic-dsh"},
        run.version,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST" and str(request.url) == DSH_URL
        assert request.content == (
            b'{"type":"client-request","rpcId":"synthetic-rpc","method":"session/create",'
            b'"payload":{"args":{"request":{"workspaceId":"synthetic-workspace",'
            b'"agentPreset":"decision-hub-v3"}}}}'
        )
        return httpx.Response(
            200,
            headers={"x-source-id": "synthetic:dsh-response"},
            content=DSH_RESPONSE_BODY,
        )

    with httpx.Client(
        transport=RecordingTransport(cassette, "synthetic-dsh", httpx.MockTransport(handler)),
        trust_env=False,
    ) as client:
        recorded = client.post(DSH_URL, json=DSH_REQUEST)
    reopened = CassetteStore(cassette.db_path, cassette.directory)
    with httpx.Client(
        transport=ReplayTransport(reopened, "synthetic-dsh"), trust_env=False
    ) as client:
        replayed = client.post(DSH_URL, json=DSH_REQUEST)
    assert recorded.status_code == replayed.status_code == 200
    assert recorded.content == replayed.content == DSH_RESPONSE_BODY
    assert replayed.headers["x-source-id"] == "synthetic:dsh-response"
    assert len(list(cassette.directory.glob("*.json"))) == 1
    assert db.execute(
        "SELECT (SELECT count(*) FROM features), (SELECT count(*) FROM research_runs), "
        "(SELECT count(*) FROM cassettes)"
    ).fetchone() == (1, 1, 1)
    assert ResearchStore(cassette.db_path).get_run(run.run_id) == run
    assert run.state is ResearchState.RUNNING
    assert run.checkpoint == {
        "source_id": sample_feature.source_id,
        "cassette_id": "synthetic-dsh",
    }


@pytest.mark.parametrize("case_id", ["first", "second"])
def test_each_fixture_invocation_starts_with_empty_tables(
    db: sqlite3.Connection,
    feature_store: FeatureStore,
    research_store: ResearchStore,
    cassette: CassetteStore,
    sample_feature: Feature,
    as_of: datetime,
    case_id: str,
) -> None:
    assert db.execute(
        "SELECT (SELECT count(*) FROM features), (SELECT count(*) FROM research_runs), "
        "(SELECT count(*) FROM cassettes)"
    ).fetchone() == (0, 0, 0)
    assert list(cassette.directory.iterdir()) == []
    feature_store.write_features([sample_feature])
    research_store.create_run("synthetic-run", sample_feature.symbol, "4h", as_of)
    with httpx.Client(
        transport=RecordingTransport(
            cassette,
            "synthetic-dsh",
            httpx.MockTransport(lambda _: httpx.Response(200, text=f"synthetic:{case_id}")),
        ),
        trust_env=False,
    ) as client:
        client.get("https://synthetic.invalid/fixture-isolation")
    assert db.execute(
        "SELECT (SELECT count(*) FROM features), (SELECT count(*) FROM research_runs), "
        "(SELECT count(*) FROM cassettes)"
    ).fetchone() == (1, 1, 1)
