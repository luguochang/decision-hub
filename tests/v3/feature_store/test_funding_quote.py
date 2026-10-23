"""合成公开报价验证真实收取时点、完整原文及无重试边界。"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.funding_adapter import FundingQuoteAdapter
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.cassette import CassetteStore, RecordingTransport, ReplayTransport
from packages.core_v3.research.state_machine import JsonValue

SYMBOL = "BTC-USDT-PERP"
KNOWN = datetime(2026, 10, 24, 1, tzinfo=UTC)
RAW: dict[str, JsonValue] = {
    "instType": "SWAP",
    "instId": "BTC-USDT-SWAP",
    "fundingRate": "-0.000123456789",
    "fundingTime": "1792807200000",
    "nextFundingTime": "1792810800000",
    "ts": "1792803600000",
    "unknownExtension": {"kept": True},
}


def test_receipt_after_full_body_keeps_future_settlement_and_all_raw(tmp_path: Path) -> None:
    current = [KNOWN]
    calls: list[httpx.Request] = []

    class Body(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield b'{"code":"0","data":'
            current[0] = KNOWN + timedelta(seconds=2)
            yield json.dumps([RAW]).encode() + b"}"

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, stream=Body())

    with (
        FeatureStore(tmp_path / "f.db") as store,
        httpx.Client(transport=httpx.MockTransport(handle), trust_env=False) as client,
    ):
        adapter = FundingQuoteAdapter(store, client, lambda: current[0])
        assert adapter.collect(SYMBOL) == 1
        assert store.get_features_as_of(SYMBOL, KNOWN, ["funding_quote"]) == []
        row = store.get_features_as_of(SYMBOL, current[0], ["funding_quote"])[0]
        assert row.known_at == current[0] and row.data["raw"] == RAW
        assert row.data["funding_rate"] == RAW["fundingRate"]
        assert row.data["funding_time"] == "2026-10-24T02:00:00+00:00"
        assert row.data["next_funding_time"] == "2026-10-24T03:00:00+00:00"
        assert row.source_id.startswith("okx:funding-rate:BTC-USDT-SWAP:")
    assert len(calls) == 1 and calls[0].url.path == "/api/v5/public/funding-rate"
    assert dict(calls[0].url.params) == {"instId": "BTC-USDT-SWAP"}


def test_identical_quote_new_receipt_retains_each_observation(tmp_path: Path) -> None:
    second = KNOWN + timedelta(seconds=1)
    clocks = iter([KNOWN.astimezone(timezone(timedelta(hours=8))), KNOWN, second])
    with (
        FeatureStore(tmp_path / "f.db") as store,
        httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(200, json={"code": "0", "data": [RAW]})
            ),
            trust_env=False,
        ) as client,
    ):
        adapter = FundingQuoteAdapter(store, client, lambda: next(clocks))
        assert [adapter.collect(SYMBOL) for _ in range(3)] == [1, 0, 1]
        rows = store.get_features_as_of(SYMBOL, second, ["funding_quote"])
        assert [row.known_at for row in rows] == [KNOWN, second]
        assert rows[0].source_id == rows[1].source_id


@pytest.mark.parametrize(
    "patch",
    [
        {"fundingRate": "NaN"},
        {"fundingRate": 0},
        {"instId": "ETH-USDT-SWAP"},
        {"instType": "FUTURES"},
        {"nextFundingTime": RAW["fundingTime"]},
        {"ts": ""},
        {"fundingTime": "-1"},
    ],
)
def test_invalid_quote_never_writes_or_retries(tmp_path: Path, patch: dict[str, object]) -> None:
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"code": "0", "data": [{**RAW, **patch}]})

    with (
        FeatureStore(tmp_path / "f.db") as store,
        httpx.Client(transport=httpx.MockTransport(handle), trust_env=False) as client,
    ):
        with pytest.raises(CoreError) as caught:
            FundingQuoteAdapter(store, client, lambda: KNOWN).collect(SYMBOL)
        assert caught.value.code == ErrorCode.FEATURE_NOT_FOUND
        assert store.get_features_as_of(SYMBOL, KNOWN, ["funding_quote"]) == []
    assert len(calls) == 1


@pytest.mark.parametrize("failure", ["http", "timeout", "api", "empty", "json", "multiple"])
def test_failed_response_is_explicit(tmp_path: Path, failure: str) -> None:
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("synthetic", request=request)
        if failure == "http":
            return httpx.Response(503)
        if failure == "json":
            return httpx.Response(200, text="not JSON")
        return httpx.Response(
            200,
            json={
                "code": "1" if failure == "api" else "0",
                "data": [] if failure == "empty" else [RAW, RAW],
            },
        )

    with (
        FeatureStore(tmp_path / "f.db") as store,
        httpx.Client(transport=httpx.MockTransport(handle), trust_env=False) as client,
    ):
        with pytest.raises(CoreError) as caught:
            FundingQuoteAdapter(store, client, lambda: KNOWN).collect(SYMBOL)
        assert caught.value.code == ErrorCode.FEATURE_NOT_FOUND
        if failure == "timeout":
            assert caught.value.context["exception_type"] == "ReadTimeout"
        assert store.get_features_as_of(SYMBOL, KNOWN, ["funding_quote"]) == []
    assert len(calls) == 1


def test_recording_reopens_and_replays_quote_without_live_transport(tmp_path: Path) -> None:
    cassettes = CassetteStore(tmp_path / "cassette.db", tmp_path / "raw-http")
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, json={"code": "0", "data": [RAW]})
    )
    with (
        FeatureStore(tmp_path / "live.db") as store,
        httpx.Client(
            transport=RecordingTransport(cassettes, "synthetic:quote", transport), trust_env=False
        ) as client,
    ):
        assert FundingQuoteAdapter(store, client, lambda: KNOWN).collect(SYMBOL) == 1
        expected = store.get_features_as_of(SYMBOL, KNOWN, ["funding_quote"])
    reopened = CassetteStore(cassettes.db_path, cassettes.directory)
    with (
        FeatureStore(tmp_path / "replay.db") as store,
        httpx.Client(
            transport=ReplayTransport(reopened, "synthetic:quote"), trust_env=False
        ) as client,
    ):
        assert FundingQuoteAdapter(store, client, lambda: KNOWN).collect(SYMBOL) == 1
        assert store.get_features_as_of(SYMBOL, KNOWN, ["funding_quote"]) == expected
