from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

NOW = datetime(2026, 11, 2, 1, tzinfo=UTC)


def api() -> Any:
    try:
        return importlib.import_module(
            "packages.kernel.decision_hub_kernel.application.positioning_live"
        )
    except ModuleNotFoundError:
        pytest.fail("T6 capture-bound live positioning sampler is missing")


def test_live_m0_requires_1441_consecutive_closes_and_current_theta() -> None:
    module = api()
    minutes = {NOW - timedelta(minutes=1440 - i): 100 * math.exp(0.0001 * i) for i in range(1441)}
    theta = module.current_threshold(minutes, as_of=NOW)
    assert theta == pytest.approx(0.25 * math.sqrt(1440 * 0.0001**2) * math.sqrt(1 / 6))
    minutes.pop(NOW - timedelta(minutes=70))
    assert module.current_threshold(minutes, as_of=NOW) is None
    assert module.current_threshold({}, as_of=NOW) is None


def test_m0_previous_completed_nonoverlap_returns_laplace1() -> None:
    module = api()
    bars = {
        NOW.replace(hour=0) - timedelta(hours=8) + timedelta(hours=i): 100 + i for i in range(10)
    }
    baseline = module.current_baseline(bars, as_of=NOW, theta=0.01)
    assert baseline == pytest.approx({"up": 3 / 5, "neutral": 1 / 5, "down": 1 / 5})
    assert module.current_baseline({}, as_of=NOW, theta=0.01) is None


def test_capture_records_original_hashes_errors_and_explicit_unknown(tmp_path: Path) -> None:
    module = api()

    def fail(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"explicit_failure": request.url.path})

    sampler = module.PositioningLiveSampler(
        root=tmp_path,
        history_root=tmp_path / "missing",
        model_index=tmp_path / "missing.json",
        transport=httpx.MockTransport(fail),
        clock=lambda: NOW,
    )
    result = asyncio.run(sampler("BTCUSDT"))
    assert len(result["metrics"]) == 14
    assert result["source_times"] == {"binance": None, "okx": None}
    assert result["probabilities"] is None and result["validated_states"] == ()
    assert result["state"] == "unknown" and result["crowding"]["long"] is None
    assert result["gaps"] and len(result["input_sha256"]) == 64
    captures = [
        json.loads(line)
        for line in (tmp_path / "captures" / "metadata.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert len(captures) >= 13
    for capture in captures:
        digest = capture["body_hash"]
        body = (tmp_path / "captures" / "raw" / digest[:2] / digest).read_bytes()
        assert hashlib.sha256(body).hexdigest() == digest
    assert all(c["status_code"] == 503 for c in captures)
    assert sampler.model_info()["status"] == "unavailable"


def test_source_completeness_rejects_partial_primary() -> None:
    module = api()
    assert module.source_times([]) == {"binance": None, "okx": None}


def test_frozen_model_reads_real_qualification_and_authenticates_states(tmp_path: Path) -> None:
    module = api()
    original = Path("packs/positioning/model.v1.json")
    index = json.loads(original.read_text(encoding="utf-8"))
    sampler = module.PositioningLiveSampler(root=tmp_path, model_index=original, clock=lambda: NOW)
    assert sampler.model_info()["status"] == "not_qualified"
    assert sampler.model_info()["training_cutoff"] == index["training_cutoff"]
    assert sampler.validated_states("BTCUSDT") == ()
    assert sampler.validated_states("ETHUSDT") == ()
    index["states_sha256"] = "0" * 64
    changed = tmp_path / "index.json"
    changed.write_text(json.dumps(index), encoding="utf-8")
    assert (
        module.PositioningLiveSampler(
            root=tmp_path, model_index=changed, clock=lambda: NOW
        ).model_info()["status"]
        == "unavailable"
    )


def test_product_live_never_imports_research_training() -> None:
    module = api()
    import ast

    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    names = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    names.extend(
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    )
    assert not any(name.startswith("research.") for name in names)


def test_primary_source_requires_recent_period_and_receipt_but_funding_allows_8h() -> None:
    module = api()
    from packages.kernel.decision_hub_kernel.ports.positioning import PositioningSnapshotV1

    metrics = ("oi_value", "global_ls_ratio", "taker_ratio", "funding_rate")
    rows = [
        PositioningSnapshotV1.model_validate(
            dict(
                symbol="BTCUSDT",
                venue="binance",
                metric=name,
                unit="USDT" if name == "oi_value" else "rate",
                status="ok",
                value="1",
                period_end=NOW - timedelta(hours=7) if name == "funding_rate" else NOW,
                fetched_at=NOW,
                source_url="https://example.test/public",
                raw_sha256="a" * 64,
            )
        )
        for name in metrics
    ]
    assert module.source_times(rows, as_of=NOW)["binance"] == NOW.isoformat()
    stale = [
        row.model_copy(update={"period_end": NOW - timedelta(minutes=16)})
        if row.metric == "oi_value"
        else row
        for row in rows
    ]
    assert module.source_times(stale, as_of=NOW)["binance"] is None
    assert module.source_times(rows, as_of=NOW + timedelta(minutes=16))["binance"] is None
    funding = [
        row.model_copy(update={"period_end": NOW - timedelta(hours=9)})
        if row.metric == "funding_rate"
        else row
        for row in rows
    ]
    assert module.source_times(funding, as_of=NOW)["binance"] is None
