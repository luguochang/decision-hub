from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

NOW = datetime(2026, 11, 2, 1, tzinfo=UTC)


def api() -> Any:
    try:
        return importlib.import_module("packages.provider_adapters.market.positioning_history")
    except ModuleNotFoundError:
        pytest.fail("T6 authenticated history and incremental public tail are missing")


def make_history(root: Path) -> Path:
    source = root / "BTCUSDT"
    source.mkdir(parents=True)
    body = b"period_end,close\n2026-11-01T00:00:00+00:00,100\n"
    (source / "bars.csv").write_bytes(body)
    (source / "manifest.json").write_text(
        json.dumps(
            dict(
                schema="positioning-history.v1",
                symbol="BTCUSDT",
                datasets={
                    "klines_1h": {
                        "files": {
                            "2026-11-01": dict(
                                filename="bars.csv",
                                sha256=hashlib.sha256(body).hexdigest(),
                                row_count=1,
                            )
                        }
                    }
                },
            )
        )
    )
    return source


def test_history_authenticates_bytes_counts_and_manifest(tmp_path: Path) -> None:
    source = make_history(tmp_path)
    window = api().HistoryWindow(tmp_path)
    rows = window.load("BTCUSDT", as_of=NOW)
    assert len(rows) == 1 and str(rows[0].value) == "100"
    assert (
        window.proof("BTCUSDT")["manifest_sha256"]
        == hashlib.sha256((source / "manifest.json").read_bytes()).hexdigest()
    )
    (source / "bars.csv").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="sha256"):
        api().HistoryWindow(tmp_path).load("BTCUSDT", as_of=NOW)


def test_history_rejects_row_count_and_future_and_path_escape(tmp_path: Path) -> None:
    source = make_history(tmp_path)
    manifest = json.loads((source / "manifest.json").read_text())
    entry = manifest["datasets"]["klines_1h"]["files"]["2026-11-01"]
    entry["row_count"] = 2
    (source / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="row_count"):
        api().HistoryWindow(tmp_path).load("BTCUSDT", as_of=NOW)
    entry["row_count"] = 1
    (source / "manifest.json").write_text(json.dumps(manifest))
    assert not api().HistoryWindow(tmp_path).load("BTCUSDT", as_of=NOW - timedelta(days=2))
    entry["filename"] = "../outside.csv"
    (source / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="path"):
        api().HistoryWindow(tmp_path).load("BTCUSDT", as_of=NOW)


def test_tail_incremental_closed_only_observed_time_restart_and_failure(tmp_path: Path) -> None:
    module = api()
    calls: list[httpx.Request] = []
    previous = NOW - timedelta(hours=1)

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if "klines" in request.url.path:
            start = int(request.url.params["startTime"])
            if request.url.params["interval"] == "1m":
                return httpx.Response(200, json=[])
            return httpx.Response(
                200,
                json=[
                    [start, "100", "100", "100", "101", "0", start + 3599999],
                    [
                        int(NOW.timestamp() * 1000),
                        "1",
                        "1",
                        "1",
                        "999",
                        "0",
                        int(NOW.timestamp() * 1000) + 3599999,
                    ],
                ],
            )
        return httpx.Response(503, json={"error": "explicit test failure"})

    tail = module.PublicTail(tmp_path, transport=httpx.MockTransport(respond), clock=lambda: NOW)
    history = [module.PositioningRow(previous, "close", module.Decimal(100), 3600)]
    rows, gaps = asyncio.run(tail.update("BTCUSDT", history, as_of=NOW))
    closes = [row for row in rows if row.metric == "close"]
    assert len(closes) == 1 and closes[0].period_end == NOW
    assert closes[0].available_at == NOW and str(closes[0].value) == "101"
    assert gaps and not any(row.value == module.Decimal(999) for row in rows)
    before = sum("klines" in r.url.path and r.url.params["interval"] == "1h" for r in calls)
    restarted = module.PublicTail(
        tmp_path, transport=httpx.MockTransport(respond), clock=lambda: NOW
    )
    asyncio.run(restarted.update("BTCUSDT", history, as_of=NOW))
    assert sum("klines" in r.url.path and r.url.params["interval"] == "1h" for r in calls) == before


def test_merge_deduplicates_reference_period_and_keeps_current_unweighted() -> None:
    module = api()
    row = module.PositioningRow(NOW, "close", module.Decimal(100), 3600)
    current = module.PositioningRow(NOW, "funding_rate", module.Decimal(".1"), 28800, NOW, False)
    assert module.merge_rows([row, row], [current, current]) == [row, current]


def test_warm_tail_keeps_received_time_after_requested_cutoff(tmp_path: Path) -> None:
    module = api()
    observed = NOW + timedelta(seconds=2)
    start = NOW - timedelta(hours=1)

    def respond(request: httpx.Request) -> httpx.Response:
        if "klines" in request.url.path and request.url.params["interval"] == "1h":
            stamp = int(start.timestamp() * 1000)
            return httpx.Response(200, json=[[stamp, "1", "1", "1", "101", "0", stamp + 3599999]])
        return httpx.Response(
            200, json=[] if "deribit" not in request.url.host else {"result": {"data": []}}
        )

    tail = module.PublicTail(
        tmp_path, transport=httpx.MockTransport(respond), clock=lambda: observed
    )
    historical = [module.PositioningRow(start, "close", module.Decimal(100), 3600)]
    rows, _ = asyncio.run(tail.update("BTCUSDT", historical, as_of=NOW))
    assert any(row.metric == "close" and row.available_at == observed for row in rows)
    from packages.kernel.decision_hub_kernel.application.positioning_features import (
        compute_features,
    )

    assert compute_features(rows, as_of=NOW).values["f1_4h"] is None


def test_taker_backfill_requests_next_bucket_start_without_skipping(tmp_path: Path) -> None:
    module = api()
    calls: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200, json=[] if "deribit" not in request.url.host else {"result": {"data": []}}
        )

    tail = module.PublicTail(tmp_path, transport=httpx.MockTransport(respond), clock=lambda: NOW)
    end = NOW - timedelta(minutes=10)
    history = [module.PositioningRow(end, "taker_ratio", module.Decimal(1), 300)]
    _, gaps = asyncio.run(tail.update("BTCUSDT", history, as_of=NOW))
    request = next(r for r in calls if "takerlongshortRatio" in r.url.path)
    assert int(request.url.params["startTime"]) == int(end.timestamp() * 1000)
    assert any("missing:taker_ratio" in gap for gap in gaps)


def test_late_polled_revision_cannot_reorder_already_observed_reference() -> None:
    module = api()
    earlier = NOW - timedelta(minutes=5)
    original = module.PositioningRow(
        earlier, "oi_value", module.Decimal(100), 300, NOW - timedelta(seconds=2)
    )
    latest = module.PositioningRow(
        NOW, "oi_value", module.Decimal(110), 300, NOW - timedelta(seconds=1)
    )
    late = module.PositioningRow(earlier, "oi_value", module.Decimal(101), 300, NOW)
    rows = module.merge_rows([original, latest], [late])
    assert rows == [original, latest]
    from packages.kernel.decision_hub_kernel.application.positioning_features import (
        compute_features,
    )

    assert compute_features(rows, as_of=NOW).state == "unknown"
