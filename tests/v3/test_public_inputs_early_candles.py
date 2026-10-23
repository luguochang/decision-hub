"""真实失败原件复现本地收盘前 confirm=1，不改旧观察或回填收取时点。"""

import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import httpx
import pytest

from apps.worker_v3.public_inputs import FreshReceipts
from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.okx_adapter import OKXAdapter
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.research.cassette import CassetteStore, RecordingTransport
from packages.core_v3.research.cassette_storage import Exchange
from packages.core_v3.research.prepared import PreparedFeature
from packages.core_v3.research.state_machine import JsonValue

from .test_public_inputs_support import SYMBOL, candle


def real_fixture() -> tuple[Exchange, Feature]:
    path = Path(__file__).parent / "fixtures/http/okx_early_confirm_minute.json"
    raw = cast(dict[str, JsonValue], json.loads(path.read_text(encoding="utf-8")))
    exchange = Exchange.model_validate_json(json.dumps(raw["exchange"]))
    assert hashlib.sha256(exchange.model_dump_json().encode()).hexdigest() == raw["original_sha256"]
    early = PreparedFeature.model_validate_json(json.dumps(raw["actual_early_feature"]))
    return exchange, Feature(
        early.feature_type, early.symbol, early.known_at, early.data, early.source_id
    )


def real_response(exchange: Exchange) -> httpx.Response:
    assert exchange.response is not None
    return httpx.Response(
        exchange.response.status,
        headers=exchange.response.headers,
        stream=httpx.ByteStream(base64.b64decode(exchange.response.body_b64, validate=True)),
    )


def test_actual_early_confirm_is_recorded_but_cannot_be_a_completed_candle(db_path: Path) -> None:
    exchange, early = real_fixture()
    cassette = CassetteStore(db_path, db_path.parent / "cassettes")
    recorded = RecordingTransport(
        cassette, "actual-early-response", httpx.MockTransport(lambda _: real_response(exchange))
    )
    end = datetime(2026, 10, 23, 20, 6, 55, 961000, tzinfo=UTC)
    with FeatureStore(db_path) as store, httpx.Client(transport=recorded) as client:
        count = OKXAdapter(store, client, lambda: early.known_at).collect_klines(
            SYMBOL, end.replace(minute=5, second=0, microsecond=0), end
        )
        assert count == 1
        rows = store.get_features_as_of(SYMBOL, early.known_at, ["kline_1m"])
        assert all(row.source_id != early.source_id for row in rows)
    replayed = cassette.load("actual-early-response", 0)
    assert replayed.response == exchange.response


def test_later_synthetic_receipt_of_same_actual_raw_keeps_both_observations(db_path: Path) -> None:
    exchange, early = real_fixture()
    later = datetime(2026, 10, 23, 20, 7, 1, tzinfo=UTC)
    with (
        FeatureStore(db_path) as store,
        httpx.Client(transport=httpx.MockTransport(lambda _: real_response(exchange))) as client,
    ):
        store.write_features([early])
        count = OKXAdapter(store, client, lambda: later).collect_klines(
            SYMBOL, later.replace(minute=6, second=0), later
        )
        assert count == 1
        rows = store.get_features_as_of(SYMBOL, later, ["kline_1m"])
        assert [row.known_at for row in rows] == [early.known_at, later]
        assert [row.source_id for row in rows] == [early.source_id, early.source_id]
        assert rows[0] == early and rows[1].data == early.data


def test_hourly_confirm_flag_does_not_override_local_receipt_clock(db_path: Path) -> None:
    opened = datetime(2026, 1, 1, 12, tzinfo=UTC)
    received = opened + timedelta(minutes=59, seconds=58)
    with (
        FeatureStore(db_path) as store,
        httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(200, json={"code": "0", "data": [candle(opened)]})
            )
        ) as client,
    ):
        assert (
            OKXAdapter(store, client, lambda: received).collect_hourly_klines(
                SYMBOL, opened, received
            )
            == 0
        )
        assert store.get_features_as_of(SYMBOL, received, ["kline_1h"]) == []


def test_actual_early_confirm_cannot_become_fresh_merely_because_pagination_crosses_close() -> None:
    exchange, early = real_fixture()
    receipts = FreshReceipts(clock=lambda: early.known_at)
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: real_response(exchange)),
        event_hooks={"response": [receipts.observe]},
    ) as client:
        client.get(exchange.request.url)
    with pytest.raises(CoreError):
        receipts.require_minute(datetime(2026, 10, 23, 20, 7, 26, tzinfo=UTC))
