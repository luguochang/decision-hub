from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

FIXTURES = Path(__file__).parents[1] / "fixtures" / "positioning"
NOW = datetime(2026, 11, 1, 13, 40, tzinfo=UTC)
PATHS = {
    "/futures/data/openInterestHist": "binance_oi",
    "/futures/data/globalLongShortAccountRatio": "binance_global",
    "/futures/data/topLongShortPositionRatio": "binance_top",
    "/futures/data/takerlongshortRatio": "binance_taker",
    "/fapi/v1/premiumIndex": "binance_premium",
    "/api/v5/public/open-interest": "okx_oi",
    "/api/v5/rubik/stat/contracts/long-short-account-ratio": "okx_global",
    "/api/v5/rubik/stat/taker-volume": "okx_taker",
    "/api/v5/public/funding-rate": "okx_funding",
    "/api/v5/public/liquidation-orders": "okx_liquidation",
    "/v5/market/account-ratio": "bybit_global",
    "/api/v2/public/get_volatility_index_data": "deribit_dvol",
}


@pytest.fixture(autouse=True)
def prohibit_network(monkeypatch: pytest.MonkeyPatch) -> None:
    async def deny(*_args: object, **_kwargs: object) -> httpx.Response:
        raise AssertionError("positioning tests must never access network")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny)


def body(name: str) -> bytes:
    return (FIXTURES / f"{name}.json").read_bytes()


async def collect(
    overrides: dict[str, object] | None = None, *, symbol: str = "BTC",
    requests: list[str] | None = None,
) -> tuple[Any, ...]:
    from packages.provider_adapters.market.positioning import PositioningAdapter

    def respond(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request.url.path)
        if request.url.path == "/api/v3/time":
            result = (overrides or {}).get("binance_time", {"serverTime": 1793540403400})
            if isinstance(result, Exception):
                raise result
            return httpx.Response(200, json=result)
        if request.url.path == "/api/v5/public/instruments":
            base = "ETH" if symbol.startswith("ETH") else "BTC"
            result = (overrides or {}).get("okx_instrument", {"code": "0", "data": [{
                "instId": f"{base}-USDT-SWAP", "instType": "SWAP",
                "ctType": "linear", "settleCcy": "USDT",
                "ctValCcy": base, "ctVal": "0.01", "ctMult": "1"}]})
            if isinstance(result, Exception):
                raise result
            return httpx.Response(200, json=result)
        name = PATHS[request.url.path]
        replacement = (overrides or {}).get(name)
        if isinstance(replacement, Exception):
            raise replacement
        if isinstance(replacement, int):
            return httpx.Response(replacement, content=body(name))
        if isinstance(replacement, bytes):
            return httpx.Response(200, content=replacement)
        if replacement is not None:
            return httpx.Response(200, json=replacement)
        return httpx.Response(200, content=body(name))

    adapter = PositioningAdapter(transport=httpx.MockTransport(respond), clock=lambda: NOW)
    return await adapter.fetch(symbol)


def item(rows: tuple[Any, ...], venue: str, metric: str) -> Any:
    return next(row for row in rows if (row.venue, row.metric) == (venue, metric))


@pytest.mark.parametrize(
    ("venue", "metric", "expected"),
    [
        ("binance", "oi_value", "7571018626.56360000"),
        ("binance", "global_ls_ratio", "2.3300"),
        ("binance", "top_ls_ratio", "1.6446"),
        ("binance", "taker_ratio", "1.0477"),
        ("binance", "funding_rate", "0.00010000"),
        ("okx", "oi_value", "2694394568.48446523281734"),
        ("okx", "global_ls_ratio", "2.41"),
        ("okx", "funding_rate", "0.0001000000000000"),
        ("deribit", "dvol", "39.44"),
    ],
)
async def test_recorded_payloads_map_latest_values(
    venue: str, metric: str, expected: str
) -> None:
    row = item(await collect(), venue, metric)
    assert row.status == "ok"
    assert row.value == Decimal(expected)
    assert row.symbol == "BTCUSDT"
    assert row.fetched_at == NOW


async def test_original_ratios_and_basis_inputs_are_retained() -> None:
    rows = await collect()
    bybit = item(rows, "bybit", "global_ls_ratio")
    assert bybit.value == Decimal("0.6853") / Decimal("0.3147")
    assert dict(bybit.raw_values) == {"buyRatio": Decimal("0.6853"),
                                     "sellRatio": Decimal("0.3147")}
    okx = item(rows, "okx", "global_ls_ratio")
    assert dict(okx.raw_values) == {"longShortRatio": Decimal("2.41")}
    taker = item(rows, "okx", "taker_ratio")
    assert taker.value == Decimal("2826639.7694") / Decimal("2009300.7812")
    basis = item(rows, "binance", "basis")
    assert basis.value == (Decimal("77970") - Decimal("77997.89478261")) / Decimal(
        "77997.89478261"
    )


async def test_milliseconds_and_closed_dvol_end_time_are_utc() -> None:
    rows = await collect()
    assert item(rows, "binance", "global_ls_ratio").period_end == datetime(
        2026, 11, 1, 13, 35, tzinfo=UTC
    )
    assert item(rows, "okx", "funding_rate").period_end == datetime.fromtimestamp(
        1793540175480 / 1000, UTC
    )
    assert item(rows, "deribit", "dvol").period_end == datetime(
        2026, 11, 1, 13, tzinfo=UTC
    )


async def test_raw_hash_uses_exact_wire_bytes_and_existing_capture_scope(tmp_path: Path) -> None:
    from packages.provider_adapters.research.raw_capture import (
        CaptureBatch,
        RawBodyArchive,
        capture_scope,
    )

    def ignore_entry(_entry: dict[str, object]) -> None:
        pass

    batch = CaptureBatch(
        "positioning-test", "positioning.v1", RawBodyArchive(tmp_path), ignore_entry)
    with capture_scope(batch):
        rows = await collect()
    row = item(rows, "binance", "oi_value")
    expected = hashlib.sha256(body("binance_oi")).hexdigest()
    assert row.raw_sha256 == expected
    assert "symbol=BTCUSDT" in row.source_url
    assert any(capture["body_hash"] == expected for capture in batch.captures)
    assert batch.archive.read(f"raw://sha256/{expected}") == body("binance_oi")


@pytest.mark.parametrize(
    ("fault", "error_code"),
    [(500, "provider_upstream_unavailable"), (429, "provider_rate_limited"),
     (403, "provider_request_rejected"), (httpx.ReadTimeout("offline"), "provider_timeout"),
     (httpx.ConnectError("offline"), "provider_transport_unavailable")],
)
async def test_one_venue_failure_does_not_discard_other_metrics(
    fault: object, error_code: str
) -> None:
    rows = await collect({"bybit_global": fault})
    failed = item(rows, "bybit", "global_ls_ratio")
    assert failed.status == "error"
    assert failed.error_code == error_code
    assert failed.value is None and failed.period_end is None
    assert item(rows, "binance", "oi_value").status == "ok"
    assert item(rows, "okx", "global_ls_ratio").status == "ok"
    assert item(rows, "deribit", "dvol").status == "ok"
    if isinstance(fault, Exception):
        assert failed.raw_sha256 is None
    else:
        assert failed.raw_sha256 == hashlib.sha256(body("bybit_global")).hexdigest()


@pytest.mark.parametrize("field", ["sumOpenInterestValue", "timestamp", "symbol"])
async def test_missing_required_fields_are_errors_not_zero(field: str) -> None:
    payload = json.loads(body("binance_oi"))
    for row in payload:
        row.pop(field)
    result = item(await collect({"binance_oi": payload}), "binance", "oi_value")
    assert result.status == "error" and result.error_code == "provider_output_invalid"
    assert result.value is None


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "garbage", "-1"])
async def test_invalid_oi_numeric_values_never_escape(value: str) -> None:
    payload = json.loads(body("binance_oi"))
    for row in payload:
        row["sumOpenInterestValue"] = value
    result = item(await collect({"binance_oi": payload}), "binance", "oi_value")
    assert result.status == "error" and result.error_code == "provider_output_invalid"
    assert result.value is None


async def test_invalid_basis_does_not_hide_valid_funding_from_same_response() -> None:
    payload = json.loads(body("binance_premium"))
    payload["indexPrice"] = "0"
    rows = await collect({"binance_premium": payload})
    assert item(rows, "binance", "basis").status == "error"
    assert item(rows, "binance", "funding_rate").value == Decimal("0.0001")


@pytest.mark.parametrize("venue_name", ["okx_oi", "bybit_global", "deribit_dvol"])
async def test_http_200_provider_error_is_not_success(venue_name: str) -> None:
    errors = {"okx_oi": {"code": "50011", "msg": "limit", "data": []},
              "bybit_global": {"retCode": 10006, "retMsg": "limit", "result": {}},
              "deribit_dvol": {"jsonrpc": "2.0", "error": {"code": 10028}}}
    rows = await collect({venue_name: errors[venue_name]})
    venue, metric = {"okx_oi": ("okx", "oi_value"),
                     "bybit_global": ("bybit", "global_ls_ratio"),
                     "deribit_dvol": ("deribit", "dvol")}[venue_name]
    row = item(rows, venue, metric)
    assert row.status == "error" and row.error_code == "provider_rate_limited"
    assert row.raw_sha256 is not None


async def test_wrong_symbol_and_future_data_are_rejected() -> None:
    payload = json.loads(body("binance_oi"))
    for row in payload:
        row["symbol"] = "ETHUSDT"
    assert item(await collect({"binance_oi": payload}), "binance", "oi_value").status == "error"
    payload = json.loads(body("bybit_global"))
    payload["result"]["list"][0]["timestamp"] = str(int((NOW + timedelta(days=1)).timestamp()*1000))
    row = item(await collect({"bybit_global": payload}), "bybit", "global_ls_ratio")
    assert row.status == "error" and row.value is None


async def test_zero_short_ratio_is_rejected_and_original_ratio_is_not_synthesized() -> None:
    payload = json.loads(body("bybit_global"))
    for row in payload["result"]["list"]:
        row["sellRatio"] = "0"
    assert item(await collect({"bybit_global": payload}), "bybit", "global_ls_ratio").value is None


async def test_liquidation_sample_is_not_presented_as_full_hour_notional() -> None:
    rows = await collect()
    for metric in ("liq_long_1h", "liq_short_1h"):
        row = item(rows, "okx", metric)
        assert row.status == "partial" and row.value == Decimal("0")
        assert row.error_code is None and row.error_message is None
        assert row.coverage_start == datetime(2026, 11, 1, 8, 33, 45, 164000, tzinfo=UTC)
        assert row.coverage_end == datetime(2026, 11, 1, 12, 18, 34, 628000, tzinfo=UTC)
        assert row.raw_sha256 == hashlib.sha256(body("okx_liquidation")).hexdigest()


async def test_contract_is_frozen_finite_and_requires_real_success_metadata() -> None:
    from packages.kernel.decision_hub_kernel.ports.positioning import PositioningSnapshotV1

    row = item(await collect(), "okx", "oi_value")
    with pytest.raises(ValidationError):
        row.value = Decimal("0")
    for patch in ({"value": "NaN"}, {"raw_sha256": "bad"}, {"raw_sha256": None},
                  {"period_end": None}, {"fetched_at": NOW.replace(tzinfo=None)},
                  {"period_end": NOW + timedelta(seconds=31)}):
        with pytest.raises(ValidationError):
            PositioningSnapshotV1.model_validate(row.model_dump() | patch)


async def test_eth_requests_are_explicitly_bound_and_not_mislabeled_btc() -> None:
    from packages.provider_adapters.market.positioning import PositioningAdapter

    urls: list[str] = []

    def response(request: httpx.Request) -> httpx.Response:
        if request.url.path in {"/api/v3/time", "/api/v5/public/instruments"}:
            return httpx.Response(200, json={"code": "0", "data": []})
        urls.append(str(request.url))
        payload = body(PATHS[request.url.path]).replace(b"BTC", b"ETH")
        return httpx.Response(200, content=payload)

    rows = await PositioningAdapter(transport=httpx.MockTransport(response),
                                    clock=lambda: NOW).fetch("ETHUSDT")
    assert all(row.symbol == "ETHUSDT" for row in rows)
    assert all("BTC" not in url and "ETH" in url for url in urls)
    assert item(rows, "binance", "oi_value").status == "ok"


async def test_recorded_fixture_provenance_matches_original_wire_bytes() -> None:
    for record in json.loads((FIXTURES / "provenance.json").read_text(encoding="utf-8")):
        assert hashlib.sha256(body(record["name"])).hexdigest() == record["raw_sha256"]


async def test_unsupported_symbol_is_rejected_before_any_request() -> None:
    with pytest.raises(ValueError, match="symbol"):
        await collect(symbol="DOGE")


async def test_response_decoding_error_does_not_abort_other_venues() -> None:
    rows = await collect({"bybit_global": httpx.DecodingError("invalid gzip")})
    failed = item(rows, "bybit", "global_ls_ratio")
    assert failed.status == "error" and failed.error_code == "provider_output_invalid"
    assert failed.raw_sha256 is None
    assert item(rows, "binance", "oi_value").status == "ok"


async def test_json_number_precision_is_preserved_as_decimal() -> None:
    payload = body("deribit_dvol").replace(b"39.44]", b"39.441234567890123456789]")
    row = item(await collect({"deribit_dvol": payload}), "deribit", "dvol")
    assert row.value == Decimal("39.441234567890123456789")


async def test_malformed_json_has_error_with_wire_hash() -> None:
    rows = await collect({"bybit_global": b"{"})
    failed = item(rows, "bybit", "global_ls_ratio")
    assert failed.error_code == "provider_output_invalid" and failed.value is None
    assert failed.raw_sha256 == hashlib.sha256(b"{").hexdigest()


async def test_taker_timestamp_is_start_and_unclosed_bucket_is_excluded() -> None:
    payload = json.loads(body("binance_taker"))
    payload.append({"buySellRatio": "99", "timestamp": int(NOW.timestamp()*1000)})
    row = item(await collect({"binance_taker": payload}), "binance", "taker_ratio")
    assert row.value == Decimal("1.0477")
    assert row.period_end == datetime(2026, 11, 1, 13, 30, tzinfo=UTC)


@pytest.mark.parametrize("seconds,valid", [(3.4, True), (30, True), (31, False)])
@pytest.mark.parametrize("name", ["binance_premium", "okx_oi"])
async def test_source_clock_lead_has_bounded_tolerance(
    name: str, seconds: float, valid: bool
) -> None:
    payload = json.loads(body(name))
    timestamp = int((NOW + timedelta(seconds=seconds)).timestamp()*1000)
    if name == "binance_premium":
        payload["time"] = timestamp
    else:
        payload["data"][0]["ts"] = str(timestamp)
    rows = await collect({name: payload})
    targets = [("binance", "funding_rate"), ("binance", "basis")] if name.startswith(
        "binance") else [("okx", "oi_value")]
    for venue, metric in targets:
        row = item(rows, venue, metric)
        assert row.status == ("ok" if valid else "error")
        assert row.error_code == (None if valid else "provider_output_invalid")


@pytest.mark.parametrize("probe,expected", [({"serverTime": 1793540403400}, 3.4),
    ({"serverTime": 1793540398000}, -2.0), (httpx.ReadTimeout("offline"), None), ({}, None)])
async def test_single_clock_probe_is_optional_and_preserves_metrics(probe: object,
                                                                   expected: float | None) -> None:
    requests: list[str] = []
    rows = await collect({"binance_time": probe}, requests=requests)
    assert requests.count("/api/v3/time") == 1
    assert len(rows) == 14
    assert all(row.clock_skew_seconds == expected for row in rows)
    assert all(row.status == "ok" for row in rows if not row.metric.startswith("liq_"))


@pytest.mark.parametrize("offsets,status,total_long,total_short", [
    ([-3600, -1800, 0], "ok", "10", "40"),
    ([-1800, -600], "partial", "10", "20"), ([], "partial", "0", "0")])
async def test_liquidation_coverage_and_contract_notional(offsets: list[int], status: str,
                                                        total_long: str, total_short: str) -> None:
    details = [{"ts": str(int((NOW+timedelta(seconds=offset)).timestamp()*1000)),
                "posSide": "long" if i == 0 else "short", "side": "sell" if i == 0 else "buy",
                "sz": "1", "bkPx": "1000" if i == 0 else "2000"}
               for i, offset in enumerate(offsets)]
    payload = {"code": "0", "data": [{"instId": "BTC-USDT-SWAP", "details": details}]}
    rows = await collect({"okx_liquidation": payload})
    for metric, total in [("liq_long_1h", total_long), ("liq_short_1h", total_short)]:
        row = item(rows, "okx", metric)
        assert row.status == status and row.value == Decimal(total) and row.unit == "USDT"
        assert row.coverage_start == (NOW+timedelta(seconds=min(offsets)) if offsets else None)
        assert row.coverage_end == (NOW+timedelta(seconds=max(offsets)) if offsets else None)


@pytest.mark.parametrize("payload,status", [({}, "error"), ({"code": "0", "data": []}, "partial"),
    ({"code": "0", "data": [{"instId": "BTC-USDT-SWAP", "details": []}]}, "partial")])
async def test_liquidation_empty_or_malformed_data_preserves_other_metrics(
    payload: object, status: str
) -> None:
    rows = await collect({"okx_liquidation": payload,
                          "okx_instrument": httpx.ReadTimeout("offline")})
    row = item(rows, "okx", "liq_long_1h")
    assert row.status == status
    assert row.value == (Decimal(0) if status == "partial" else None)
    assert row.coverage_start is None and row.coverage_end is None
    assert item(rows, "binance", "oi_value").status == "ok"


@pytest.mark.parametrize("offset,size,value,status", [
    (1, "1", "0", "partial"), (0, "0", None, "error")])
async def test_liquidation_amount_excludes_future_and_zero_size(
    offset: int, size: str, value: str | None, status: str
) -> None:
    payload = {"code": "0", "data": [{"instId": "BTC-USDT-SWAP", "details": [{
        "ts": str(int((NOW+timedelta(seconds=offset)).timestamp()*1000)),
        "posSide": "long", "side": "sell", "sz": size, "bkPx": "1000"}]}]}
    row = item(await collect({"okx_liquidation": payload}), "okx", "liq_long_1h")
    assert row.status == status and row.value == (Decimal(value) if value is not None else None)
