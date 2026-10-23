"""小时历史使用真实临时 SQLite/HTTP cassette，不请求实际市场或模型。"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.okx_adapter import OKXAdapter
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.cassette import CassetteStore, RecordingTransport, ReplayTransport

START = datetime(2026, 10, 20, tzinfo=UTC)
END = START + timedelta(hours=4)
RECEIVED = datetime(2026, 10, 24, tzinfo=UTC)
TS = 1792454400000
SYMBOL = "BTC-USDT-PERP"


def candle(hour: int, confirm: str = "1") -> list[str]:
    return [
        str(TS + hour * 3_600_000),
        "100.000000000000000001",
        "102",
        "99",
        "101.000000000000000001",
        "12",
        "3.000000000000000001",
        "300.0",
        confirm,
    ]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[FeatureStore]:
    with FeatureStore(tmp_path / "hourly.sqlite3") as result:
        yield result


def test_hourly_pages_300_after_older_confirmed_only_and_keep_raw_precision(
    store: FeatureStore,
) -> None:
    requests: list[httpx.Request] = []
    pages = iter([[candle(4), candle(3), candle(2, "0")], [candle(1), candle(0), candle(-1)]])
    times = iter([RECEIVED, RECEIVED + timedelta(seconds=1)])

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"code": "0", "data": next(pages)})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        count = OKXAdapter(store, client, lambda: next(times)).collect_hourly_klines(
            SYMBOL, START, END
        )
    assert count == 3
    assert [request.url.params["after"] for request in requests] == [
        str(TS + 4 * 3_600_000),
        str(TS + 2 * 3_600_000),
    ]
    assert all(
        request.url.params["bar"] == "1H"
        and request.url.params["limit"] == "300"
        and request.url.params["instId"] == "BTC-USDT-SWAP"
        for request in requests
    )
    rows = store.get_features_as_of(SYMBOL, RECEIVED + timedelta(seconds=1), ["kline_1h"])
    assert len(rows) == 3 and sorted(row.data["event_time"] for row in rows) == [
        "2026-10-20T00:00:00+00:00",
        "2026-10-20T01:00:00+00:00",
        "2026-10-20T03:00:00+00:00",
    ]
    assert all(row.data["close"] == "101.000000000000000001" for row in rows)
    assert all(row.data["raw"][1] == "100.000000000000000001" for row in rows)
    assert (
        store.get_features_as_of(SYMBOL, RECEIVED - timedelta(microseconds=1), ["kline_1h"]) == []
    )


@pytest.mark.parametrize("method", ["collect_hourly_klines", "collect_klines"])
@pytest.mark.parametrize(
    "field,value",
    [
        (1, "0"),
        (1, "-1"),
        (2, "100"),
        (3, "102"),
        (4, "0"),
        (4, "-1"),
        (5, "-1"),
        (6, "-1"),
        (7, "-1"),
    ],
)
def test_confirmed_ohlcv_must_have_positive_consistent_prices_and_nonnegative_volumes(
    store: FeatureStore,
    method: str,
    field: int,
    value: str,
) -> None:
    raw = candle(0)
    raw[field] = value
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"code": "0", "data": [raw]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter = OKXAdapter(store, client, lambda: RECEIVED)
        with pytest.raises(CoreError) as caught:
            getattr(adapter, method)(SYMBOL, START, END)
    assert caught.value.code == ErrorCode.FEATURE_NOT_FOUND
    assert caught.value.context["reason"] == "invalid_data" and calls == 1
    assert store.get_features_as_of(SYMBOL, RECEIVED, ["kline_1h", "kline_1m"]) == []


@pytest.mark.parametrize(
    "bad",
    [
        httpx.Response(429, text="limited"),
        httpx.Response(200, json={"code": "51000", "data": []}),
        httpx.Response(200, json={"code": "0", "data": [["broken"]]}),
        httpx.Response(200, text="not JSON"),
    ],
)
def test_hourly_http_and_bad_fields_fail_once(store: FeatureStore, bad: httpx.Response) -> None:
    calls: list[httpx.Request] = []
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: calls.append(request) or bad)
    ) as client:
        with pytest.raises(CoreError):
            OKXAdapter(store, client, lambda: RECEIVED).collect_hourly_klines(SYMBOL, START, END)
    assert len(calls) == 1
    assert store.get_features_as_of(SYMBOL, RECEIVED, ["kline_1h"]) == []


def test_hourly_repeat_page_does_not_loop(store: FeatureStore) -> None:
    calls: list[httpx.Request] = []
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: (
                calls.append(request)
                or httpx.Response(200, json={"code": "0", "data": [candle(2)]})
            )
        )
    ) as client:
        with pytest.raises(CoreError) as caught:
            OKXAdapter(store, client, lambda: RECEIVED).collect_hourly_klines(SYMBOL, START, END)
    assert caught.value.context["reason"] == "pagination_no_progress"
    assert len(calls) == 2


@pytest.mark.parametrize(
    "start,end", [(START.replace(tzinfo=None), END), (END, START), (START, START)]
)
def test_invalid_hourly_window_never_requests(
    store: FeatureStore, start: datetime, end: datetime
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("invalid request reached transport")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client, pytest.raises(ValueError):
        OKXAdapter(store, client).collect_hourly_klines(SYMBOL, start, end)


def test_hourly_receipt_is_after_full_body_and_normalizes_offset(store: FeatureStore) -> None:
    current = [RECEIVED]

    class Delayed(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield b'{"code":"0","data":'
            current[0] = RECEIVED + timedelta(seconds=3)
            yield json.dumps([candle(0)]).encode() + b"}"

    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=Delayed()))
    ) as client:
        instance = OKXAdapter(
            store, client, lambda: current[0].astimezone(timezone(timedelta(hours=8)))
        )
        assert instance.collect_hourly_klines(SYMBOL, START, END) == 1
    assert store.get_features_as_of(SYMBOL, RECEIVED, ["kline_1h"]) == []
    row = store.get_features_as_of(SYMBOL, current[0], ["kline_1h"])[0]
    assert row.known_at == current[0] and row.known_at.tzinfo is UTC


def test_hourly_source_namespace_is_distinct_from_minute(store: FeatureStore) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": "0", "data": [candle(0)]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        instance = OKXAdapter(store, client, lambda: RECEIVED)
        assert instance.collect_hourly_klines(SYMBOL, START, END) == 1
        assert instance.collect_klines(SYMBOL, START, END) == 1
    hourly = store.get_features_as_of(SYMBOL, RECEIVED, ["kline_1h"])[0]
    minute = store.get_features_as_of(SYMBOL, RECEIVED, ["kline_1m"])[0]
    assert hourly.source_id != minute.source_id


def test_hourly_cassette_replays_in_separate_store(tmp_path: Path, store: FeatureStore) -> None:
    cassettes = CassetteStore(tmp_path / "cassette.sqlite3", tmp_path / "originals")
    wrapped = httpx.MockTransport(
        lambda _: httpx.Response(200, json={"code": "0", "data": [candle(0)]})
    )
    with httpx.Client(transport=RecordingTransport(cassettes, "synthetic:1h", wrapped)) as client:
        assert (
            OKXAdapter(store, client, lambda: RECEIVED).collect_hourly_klines(SYMBOL, START, END)
            == 1
        )
    with (
        FeatureStore(tmp_path / "replay.sqlite3") as replayed,
        httpx.Client(
            transport=ReplayTransport(
                CassetteStore(cassettes.db_path, cassettes.directory), "synthetic:1h"
            )
        ) as client,
    ):
        assert (
            OKXAdapter(replayed, client, lambda: RECEIVED).collect_hourly_klines(SYMBOL, START, END)
            == 1
        )
        assert replayed.get_features_as_of(
            SYMBOL, RECEIVED, ["kline_1h"]
        ) == store.get_features_as_of(SYMBOL, RECEIVED, ["kline_1h"])
