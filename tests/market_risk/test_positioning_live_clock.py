from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from packages.kernel.decision_hub_kernel.application.positioning_live import PositioningLiveSampler

NOW = datetime(2026, 11, 2, 12, tzinfo=UTC)
STAMP = int(NOW.timestamp() * 1000)


def public_fixture(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.endswith("premiumIndex"):
        return httpx.Response(
            200,
            json=dict(
                symbol="BTCUSDT",
                time=STAMP + 4000,
                markPrice="100",
                indexPrice="100",
                lastFundingRate=".0001",
            ),
        )
    if path.endswith("openInterestHist"):
        return httpx.Response(
            200, json=[dict(symbol="BTCUSDT", timestamp=STAMP, sumOpenInterestValue="100")]
        )
    if path.endswith(("globalLongShortAccountRatio", "topLongShortPositionRatio")):
        return httpx.Response(
            200, json=[dict(symbol="BTCUSDT", timestamp=STAMP, longShortRatio="1.5")]
        )
    if path.endswith("takerlongshortRatio"):
        return httpx.Response(200, json=[dict(timestamp=STAMP - 300000, buySellRatio="1.2")])
    if path.endswith("/time"):
        return httpx.Response(200, json=dict(serverTime=STAMP))
    if request.url.host == "www.okx.com":
        return okx_fixture(request)
    return httpx.Response(503, json=dict(explicit_clock_fixture_unavailable=path))


def okx_fixture(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    data: list[object] = []
    if path.endswith("open-interest"):
        data = [dict(instId="BTC-USDT-SWAP", ts=str(STAMP + 4500), oiUsd="100")]
    elif path.endswith("long-short-account-ratio"):
        data = [[str(STAMP), "1.5"]]
    elif path.endswith("taker-volume"):
        data = [[str(STAMP), "10", "12"]]
    elif path.endswith("funding-rate"):
        data = [dict(instId="BTC-USDT-SWAP", ts=str(STAMP), fundingRate=".0001")]
    return httpx.Response(200, json=dict(code="0", data=data))


@pytest.mark.parametrize("advance", [True, False])
def test_sampler_waits_before_actual_asof_and_binds_observation_without_rewriting_time(
    tmp_path: Path,
    advance: bool,
) -> None:
    clock, waits = [NOW], []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        if advance:
            clock[0] += timedelta(seconds=seconds)

    sampler = PositioningLiveSampler(
        root=tmp_path,
        history_root=tmp_path / "missing-history",
        model_index=tmp_path / "missing-model",
        transport=httpx.MockTransport(public_fixture),
        clock=lambda: clock[0],
        sleep=sleep,
    )
    row = asyncio.run(sampler("BTCUSDT"))
    assert waits == [4.5]
    assert row["as_of"] == clock[0].isoformat()
    assert row["source_clock"]["status"] == ("caught_up" if advance else "unknown")
    expected = NOW.isoformat() if advance else None
    assert row["source_times"] == dict(binance=expected, okx=expected)
    funding = next(
        metric
        for metric in row["metrics"]
        if metric["venue"] == "binance" and metric["metric"] == "funding_rate"
    )
    assert funding["period_end"] == (NOW + timedelta(seconds=4)).isoformat()
    assert funding["fetched_at"] == NOW.isoformat()
    proof = json.loads(Path(row["input_ref"]).read_bytes())
    assert proof["source_clock"] == row["source_clock"]
    assert proof["as_of"] == row["as_of"]
    if not advance:
        assert any("clock_not_caught_up" in gap for gap in row["gaps"])
