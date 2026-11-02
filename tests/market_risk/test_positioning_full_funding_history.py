from __future__ import annotations

import hashlib
import importlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

NOW = datetime(2026, 11, 2, 4, tzinfo=UTC)


def api() -> Any:
    try:
        return importlib.import_module(
            "packages.provider_adapters.market.positioning_funding_history"
        )
    except ModuleNotFoundError:
        pytest.fail("bounded OKX funding history adapter is missing")


def raw() -> bytes:
    return json.dumps(
        {
            "code": "0",
            "msg": "",
            "data": [
                {
                    "instId": "BTC-USDT-SWAP",
                    "fundingTime": str(
                        int((NOW.replace(hour=0) - timedelta(hours=8 * i)).timestamp() * 1000)
                    ),
                    "fundingRate": "0.01",
                    "realizedRate": str((i - 1) / 10000),
                    "method": "current_period",
                    "formulaType": "withRate",
                }
                for i in range(3)
            ],
        }
    ).encode()


def test_parser_uses_realized_rate_keeps_original_fields_and_actual_fetch_visibility() -> None:
    rows = api().parse_history(raw(), symbol="BTCUSDT", fetched_at=NOW)
    assert len(rows) == 3
    assert str(rows[-1].rate) == "-0.0001"
    assert all(row.available_at == NOW and row.cadence_seconds == 28800 for row in rows)
    assert rows[-1].raw_fields["fundingRate"] == "0.01"
    assert rows[-1].raw_fields["realizedRate"] == "-0.0001"
    assert rows[-1].raw_sha256 == hashlib.sha256(raw()).hexdigest()
    assert rows[-1].kind == "reference"


@pytest.mark.parametrize(
    "damage", ["wrong_symbol", "nan", "future", "missing_realized", "too_many"]
)
def test_invalid_or_oversized_history_is_not_silently_accepted(damage: str) -> None:
    body = json.loads(raw())
    if damage == "wrong_symbol":
        body["data"][0]["instId"] = "ETH-USDT-SWAP"
    if damage == "nan":
        body["data"][0]["realizedRate"] = "NaN"
    if damage == "future":
        body["data"][0]["fundingTime"] = str(int((NOW + timedelta(days=1)).timestamp() * 1000))
    if damage == "missing_realized":
        del body["data"][0]["realizedRate"]
    if damage == "too_many":
        body["data"] *= 101
    with pytest.raises(ValueError):
        api().parse_history(json.dumps(body).encode(), symbol="BTCUSDT", fetched_at=NOW)


@pytest.mark.asyncio
async def test_bootstrap_exact_one_get_then_readback_and_attempt_cannot_repeat(
    tmp_path: Path,
) -> None:
    requests = []

    def serve(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=raw(), headers={"content-type": "application/json"})

    store = api().OkxFundingHistory(
        tmp_path, transport=httpx.MockTransport(serve), clock=lambda: NOW
    )
    receipt = await store.bootstrap("BTCUSDT")
    assert len(requests) == 1
    assert requests[0].url.params["limit"] == "300"
    assert receipt["status"] == "captured"
    assert receipt["row_count"] == 3
    assert len(store.load("BTCUSDT")) == 3
    assert (tmp_path / "BTCUSDT/bootstrap-receipt.json").exists()
    with pytest.raises(ValueError, match="already_attempted"):
        await store.bootstrap("BTCUSDT")
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_update_failure_does_not_refresh_old_observations_or_retry(tmp_path: Path) -> None:
    requests = []

    def serve(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=raw()) if len(requests) == 1 else httpx.Response(429)

    clock = [NOW]
    store = api().OkxFundingHistory(
        tmp_path, transport=httpx.MockTransport(serve), clock=lambda: clock[0]
    )
    await store.bootstrap("BTCUSDT")
    before = store.load("BTCUSDT")
    clock[0] += timedelta(minutes=5)
    rows, gaps = await store.update("BTCUSDT", as_of=clock[0])
    assert len(requests) == 2 and requests[-1].url.params["limit"] == "2"
    assert rows == before and gaps
    assert all(row.available_at == NOW for row in rows)


def test_store_missing_pointer_is_explicit_empty(tmp_path: Path) -> None:
    assert api().OkxFundingHistory(tmp_path).load("BTCUSDT") == ()


@pytest.mark.parametrize("body", [None, [], 1, "unexpected"])
def test_top_level_payload_is_normalized_to_invalid_output(body: object) -> None:
    with pytest.raises(ValueError, match="payload_invalid"):
        api().parse_history(json.dumps(body).encode(), symbol="BTCUSDT", fetched_at=NOW)


@pytest.mark.asyncio
async def test_nonobject_update_retains_prior_and_is_not_retried(tmp_path: Path) -> None:
    requests = []

    def serve(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=raw() if len(requests) == 1 else b"null")

    store = api().OkxFundingHistory(
        tmp_path, transport=httpx.MockTransport(serve), clock=lambda: NOW
    )
    await store.bootstrap("BTCUSDT")
    before = store.load("BTCUSDT")
    rows, gaps = await store.update("BTCUSDT", as_of=NOW)
    assert rows == before and gaps == ["funding_okx_update_failed:ValueError"]
    assert len(requests) == 2
