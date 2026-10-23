"""真实 httpx 客户端与临时 SQLite 验证采集边界和事前时点。"""

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store import okx_adapter
from packages.core_v3.feature_store.storage import FeatureStore

START = datetime(2026, 10, 20, tzinfo=UTC)
END = START + timedelta(minutes=4)
RECEIVED = datetime(2026, 10, 23, 10, tzinfo=UTC)
SYMBOL = "BTC-USDT-PERP"
TS = 1792454400000


def candle(minute: int, confirm: str = "1", close: str = "67500.123456789012345678") -> list[str]:
    return [
        str(TS + minute * 60000),
        "67500.000000000000000001",
        "67600",
        "67400",
        close,
        "100",
        "1.000000000000000001",
        "67500.123456789012345678",
        confirm,
    ]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[FeatureStore]:
    with FeatureStore(tmp_path / "features.sqlite3") as result:
        yield result


def adapter(
    store: FeatureStore,
    handler: Callable[[httpx.Request], httpx.Response],
    clock: Callable[[], datetime] = lambda: RECEIVED,
) -> "okx_adapter.OKXAdapter":
    client = httpx.Client(transport=httpx.MockTransport(handler), trust_env=False)
    return okx_adapter.OKXAdapter(store=store, client=client, clock=clock)


def test_pagination_keeps_window_boundaries_precision_and_response_time(
    store: FeatureStore,
) -> None:
    pages = iter([[candle(4), candle(3), candle(2, "0")], [candle(1), candle(0), candle(-1)]])
    clocks = iter([RECEIVED, RECEIVED + timedelta(seconds=1)])
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"code": "0", "msg": "", "data": next(pages)})

    result = adapter(store, handle, lambda: next(clocks)).collect_klines(SYMBOL, START, END)
    assert result == 3
    assert [r.url.params["after"] for r in requests] == [str(TS + 240000), str(TS + 120000)]
    assert all(r.url.params["instId"] == "BTC-USDT-SWAP" for r in requests)
    assert all(r.url.params["bar"] == "1m" for r in requests)
    assert (
        store.get_features_as_of(SYMBOL, RECEIVED - timedelta(microseconds=1), ["kline_1m"]) == []
    )
    first = store.get_features_as_of(SYMBOL, RECEIVED, ["kline_1m"])
    assert len(first) == 1
    assert first[0].data["event_time"] == "2026-10-20T00:03:00+00:00"
    rows = store.get_features_as_of(SYMBOL, RECEIVED + timedelta(seconds=1), ["kline_1m"])
    assert sorted(row.data["event_time"] for row in rows) == [
        "2026-10-20T00:00:00+00:00",
        "2026-10-20T00:01:00+00:00",
        "2026-10-20T00:03:00+00:00",
    ]
    assert all(row.data["close"] == "67500.123456789012345678" for row in rows)
    assert all(row.data["raw"][1] == "67500.000000000000000001" for row in rows)


def test_identical_source_keeps_first_known_at_and_revision_appends(store: FeatureStore) -> None:
    observations = iter([candle(0), candle(0), candle(0, close="67501")])
    times = iter([RECEIVED, RECEIVED + timedelta(seconds=1), RECEIVED + timedelta(seconds=2)])
    instance = adapter(
        store,
        lambda _: httpx.Response(200, json={"code": "0", "msg": "", "data": [next(observations)]}),
        lambda: next(times),
    )
    assert instance.collect_klines(SYMBOL, START, END) == 1
    assert instance.collect_klines(SYMBOL, START, END) == 0
    assert instance.collect_klines(SYMBOL, START, END) == 1
    rows = store.get_features_as_of(SYMBOL, RECEIVED + timedelta(seconds=2), ["kline_1m"])
    assert len(rows) == 2
    assert rows[0].known_at == RECEIVED
    assert rows[0].source_id != rows[1].source_id
    assert rows[0].source_id.startswith("okx:")
    assert [row.data["close"] for row in rows] == ["67500.123456789012345678", "67501"]


def test_repeated_page_fails_instead_of_looping(store: FeatureStore) -> None:
    instance = adapter(
        store, lambda _: httpx.Response(200, json={"code": "0", "msg": "", "data": [candle(2)]})
    )
    with pytest.raises(CoreError) as raised:
        instance.collect_klines(SYMBOL, START, END)
    assert raised.value.code == ErrorCode.FEATURE_NOT_FOUND
    assert raised.value.context["reason"] == "pagination_no_progress"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(429, json={"code": "50011", "msg": "Rate limit reached", "data": []}),
        httpx.Response(200, json={"code": "51000", "msg": "Parameter error", "data": []}),
        httpx.Response(200, text="invalid json"),
        httpx.Response(200, json={"code": "0", "data": None}),
        httpx.Response(200, json={"code": "0", "data": [["broken"]]}),
        httpx.Response(200, json={"code": "0", "data": [candle(0, close="NaN")]}),
    ],
)
def test_response_failure_is_explicit_and_never_writes(
    store: FeatureStore,
    response: httpx.Response,
) -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return response

    with pytest.raises(CoreError) as raised:
        adapter(store, handle).collect_klines(SYMBOL, START, END)
    assert raised.value.code == ErrorCode.FEATURE_NOT_FOUND
    assert len(requests) == 1
    assert store.get_features_as_of(SYMBOL, RECEIVED, ["kline_1m"]) == []


def test_network_failure_is_explicit_without_retry(store: FeatureStore) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection failed", request=request)

    with pytest.raises(CoreError) as raised:
        adapter(store, handle).collect_klines(SYMBOL, START, END)
    assert raised.value.context["reason"] == "http_error"


def test_funding_history_paginates_and_retains_documented_fields(store: FeatureStore) -> None:
    raw = {
        "instId": "BTC-USDT-SWAP",
        "fundingTime": str(TS),
        "fundingRate": "-0.000123456789",
        "realizedRate": "-0.000123456788",
        "method": "current_period",
    }
    pages = iter([[{**raw, "fundingTime": str(TS + 60000)}], [raw]])
    instance = adapter(
        store, lambda _: httpx.Response(200, json={"code": "0", "msg": "", "data": next(pages)})
    )
    assert instance.collect_funding_rates(SYMBOL, START, END) == 2
    rows = store.get_features_as_of(SYMBOL, RECEIVED, ["funding_rate"])
    assert len(rows) == 2
    assert all(row.known_at == RECEIVED for row in rows)
    assert rows[0].data["funding_rate"] == "-0.000123456789"
    assert rows[0].data["realized_rate"] == "-0.000123456788"
    assert any(row.data["raw"] == raw for row in rows)


def test_current_oi_keeps_event_time_separate_from_availability(store: FeatureStore) -> None:
    raw = {
        "instType": "SWAP",
        "instId": "BTC-USDT-SWAP",
        "oi": "100.123456789",
        "oiCcy": "1.000000000000000001",
        "oiUsd": "67500.123456789012345678",
        "ts": str(TS),
    }

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v5/public/open-interest"
        assert request.url.params["instType"] == "SWAP"
        return httpx.Response(200, json={"code": "0", "msg": "", "data": [raw]})

    assert adapter(store, handle).collect_open_interest(SYMBOL) == 1
    assert store.get_features_as_of(SYMBOL, START, ["oi"]) == []
    row = store.get_features_as_of(SYMBOL, RECEIVED, ["oi"])[0]
    assert row.known_at == RECEIVED
    assert row.data == {
        "event_time": "2026-10-20T00:00:00+00:00",
        "oi": "100.123456789",
        "oi_ccy": "1.000000000000000001",
        "oi_usd": "67500.123456789012345678",
        "raw": raw,
    }


@pytest.mark.parametrize("start,end", [(START.replace(tzinfo=None), END), (END, START)])
def test_invalid_window_fails_before_request(
    store: FeatureStore, start: datetime, end: datetime
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        pytest.fail("invalid window must not make a request")

    with pytest.raises(ValueError):
        adapter(store, handle).collect_klines(SYMBOL, start, end)


@pytest.mark.parametrize("realized", [None, ""])
def test_unavailable_realized_rate_is_preserved_without_inventing_actual(
    store: FeatureStore,
    realized: str | None,
) -> None:
    raw = {
        "instId": "BTC-USDT-SWAP",
        "instType": "SWAP",
        "fundingTime": str(TS),
        "fundingRate": "0.0001",
        "method": "current_period",
        "formulaType": "withRate",
    }
    if realized is not None:
        raw["realizedRate"] = realized
    instance = adapter(store, lambda _: httpx.Response(200, json={"code": "0", "data": [raw]}))
    assert instance.collect_funding_rates(SYMBOL, START, END) == 1
    row = store.get_features_as_of(SYMBOL, RECEIVED, ["funding_rate"])[0]
    assert row.data["raw"] == raw
    if realized is None:
        assert "realized_rate" not in row.data
    else:
        assert row.data["realized_rate"] == ""


def test_optional_oi_units_are_not_filled_with_zero(store: FeatureStore) -> None:
    raw = {"instType": "SWAP", "instId": "BTC-USDT-SWAP", "oi": "100", "ts": str(TS)}
    instance = adapter(store, lambda _: httpx.Response(200, json={"code": "0", "data": [raw]}))
    assert instance.collect_open_interest(SYMBOL) == 1
    row = store.get_features_as_of(SYMBOL, RECEIVED, ["oi"])[0]
    assert row.data == {"event_time": "2026-10-20T00:00:00+00:00", "oi": "100", "raw": raw}


def test_known_at_is_recorded_after_complete_response_body(store: FeatureStore) -> None:
    current = [RECEIVED]

    class DelayedBody(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield b'{"code":"0","data":'
            current[0] = RECEIVED + timedelta(seconds=2)
            yield json.dumps([candle(0)]).encode() + b"}"

    instance = adapter(
        store, lambda _: httpx.Response(200, stream=DelayedBody()), lambda: current[0]
    )
    assert instance.collect_klines(SYMBOL, START, END) == 1
    assert store.get_features_as_of(SYMBOL, RECEIVED, ["kline_1m"]) == []
    assert len(store.get_features_as_of(SYMBOL, current[0], ["kline_1m"])) == 1


def test_cli_collects_all_sources_into_real_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_path = tmp_path / "cli.sqlite3"
    real_client = httpx.Client

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v5/market/history-candles":
            data = [candle(0)]
        elif request.url.path == "/api/v5/public/funding-rate-history":
            data = [
                {
                    "instId": "BTC-USDT-SWAP",
                    "fundingRate": "0.0001",
                    "realizedRate": "0.00009",
                    "fundingTime": str(TS),
                }
            ]
        else:
            assert request.url.path == "/api/v5/public/open-interest"
            data = [
                {
                    "instId": "BTC-USDT-SWAP",
                    "instType": "SWAP",
                    "oi": "10",
                    "oiCcy": "1",
                    "oiUsd": "67500",
                    "ts": str(TS),
                }
            ]
        return httpx.Response(200, json={"code": "0", "msg": "", "data": data})

    def client_factory(*, timeout: int, trust_env: bool) -> httpx.Client:
        assert trust_env is True
        return real_client(
            timeout=timeout, trust_env=trust_env, transport=httpx.MockTransport(handle)
        )

    monkeypatch.setattr(okx_adapter, "FeatureStore", lambda: FeatureStore(db_path))
    monkeypatch.setattr(okx_adapter.httpx, "Client", client_factory)
    assert (
        okx_adapter.main(
            ["--symbol", SYMBOL, "--start", START.isoformat(), "--end", END.isoformat()]
        )
        == 0
    )
    output = json.loads(capsys.readouterr().out)
    assert output["written"] == {"kline_1m": 1, "funding_rate": 1, "oi": 1}
    assert output["db_path"] == str(db_path.resolve())
    with FeatureStore(db_path) as result:
        rows = result.get_features_as_of(
            SYMBOL, datetime.max.replace(tzinfo=UTC), ["kline_1m", "funding_rate", "oi"]
        )
    assert {row.feature_type for row in rows} == {"kline_1m", "funding_rate", "oi"}
