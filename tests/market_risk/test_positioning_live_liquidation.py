from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from packages.kernel.decision_hub_kernel.application.positioning_live import (
    PositioningLiveSampler,
    source_times,
)
from packages.kernel.decision_hub_kernel.ports.positioning import PositioningSnapshotV1

NOW = datetime(2026, 11, 2, 12, tzinfo=UTC)


@pytest.mark.parametrize("field", ["fetched_at", "period_end"])
def test_future_primary_source_is_not_fresh(field: str) -> None:
    rows = [
        PositioningSnapshotV1.model_validate(
            dict(
                symbol="BTCUSDT",
                venue="binance",
                metric=name,
                unit="USDT" if name == "oi_value" else "rate",
                status="ok",
                value="1",
                period_end=NOW,
                fetched_at=NOW,
                source_url="https://example.test/explicit-fixture",
                raw_sha256="a" * 64,
            )
        )
        for name in ("oi_value", "global_ls_ratio", "taker_ratio", "funding_rate")
    ]
    rows[0] = rows[0].model_copy(update={field: NOW + timedelta(seconds=1)})
    assert source_times(rows, as_of=NOW)["binance"] is None


def respond(request: httpx.Request, complete: bool) -> httpx.Response:
    stamp = int(NOW.timestamp() * 1000)
    if request.url.path.endswith("liquidation-orders"):
        return httpx.Response(
            200,
            json={
                "code": "0",
                "data": [
                    {
                        "instId": "BTC-USDT-SWAP",
                        "details": [
                            dict(
                                ts=str(stamp - (3600000 if complete else 1800000)),
                                posSide="long",
                                side="sell",
                                sz="1",
                                bkPx="100",
                            ),
                            dict(ts=str(stamp), posSide="short", side="buy", sz="1", bkPx="50"),
                        ],
                    }
                ],
            },
        )
    if request.url.path.endswith("instruments"):
        return httpx.Response(
            200,
            json={
                "code": "0",
                "data": [
                    dict(
                        instId="BTC-USDT-SWAP",
                        instType="SWAP",
                        ctType="linear",
                        settleCcy="USDT",
                        ctValCcy="BTC",
                        ctVal="1",
                        ctMult="1",
                    )
                ],
            },
        )
    return httpx.Response(503, json={"explicit_fixture_failure": request.url.path})


@pytest.mark.parametrize("complete", [True, False])
def test_live_sampler_accumulates_actual_coverage_and_binds_reference_proof(
    tmp_path: Path,
    complete: bool,
) -> None:
    sampler = PositioningLiveSampler(
        root=tmp_path,
        history_root=tmp_path / "missing-history",
        model_index=tmp_path / "missing-index.json",
        transport=httpx.MockTransport(lambda request: respond(request, complete)),
        clock=lambda: NOW,
    )
    result = asyncio.run(sampler("BTCUSDT"))
    assert result["liquidation"]["liquidation_complete"] is complete
    assert result["liquidation"]["liquidation_reference_hours"] == 0
    assert result["liquidation"]["liquidation_long_1h"] == 100
    assert result["liquidation"]["liquidation_short_1h"] == 50
    assert result["liquidation"]["liquidation_percentile99"] is None
    reference = result["liquidation_reference"]
    assert reference["status"] == "unknown"
    original = Path(reference["observation_ref"])
    assert hashlib.sha256(original.read_bytes()).hexdigest() == reference["observation_sha256"]
    proof = json.loads(Path(result["input_ref"]).read_bytes())
    assert proof["liquidation_reference"] == reference
    assert (
        hashlib.sha256(Path(result["input_ref"]).read_bytes()).hexdigest() == result["input_sha256"]
    )
