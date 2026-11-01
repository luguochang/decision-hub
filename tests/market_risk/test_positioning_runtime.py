from __future__ import annotations

import asyncio
import importlib
import json
from datetime import UTC, datetime, timedelta

import pytest

from packages.kernel.decision_hub_kernel.persistence.db import Database
from packages.kernel.decision_hub_kernel.persistence.risk_records import (
    RiskConditionEvaluationRecord,
)

NOW = datetime(2026, 11, 1, 16, tzinfo=UTC)


def module():
    return importlib.import_module(
        "packages.kernel.decision_hub_kernel.application.positioning_runtime"
    )


def collected(symbol, at=NOW):
    return dict(
        symbol=symbol,
        as_of=at.isoformat(),
        features={},
        state="unknown",
        crowding={"long": None, "short": None},
        metrics=[
            dict(
                venue="binance",
                metric="oi_value",
                value="123",
                status="ok",
                period_end=at.isoformat(),
                fetched_at=at.isoformat(),
                source_url="https://example.test/explicit-fixture",
            )
        ],
        source_times={"binance": at.isoformat(), "okx": at.isoformat()},
        gaps=["explicit_fixture_features_unavailable"],
        input_sha256="a" * 64,
    )


def test_empty_store_keeps_both_symbols_and_unknown_values(tmp_path):
    value = module().PositioningRuntimeStore(tmp_path).overview("owner", as_of=NOW)
    assert value["schema_version"] == "positioning-overview.v1"
    assert value["owner_id"] == "owner"
    assert len(value["instruments"]) == 2
    assert all(row["crowding"]["long"] is None for row in value["instruments"])
    assert all(row["tail"]["down_3pct"] is None for row in value["instruments"])
    assert not tmp_path.exists() or not list(tmp_path.iterdir())


def test_store_verifies_bytes_and_get_has_no_write(tmp_path):
    store = module().PositioningRuntimeStore(tmp_path)
    store.save([collected("BTCUSDT"), collected("ETHUSDT")], as_of=NOW)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    value = store.overview("owner", as_of=NOW)
    assert value["instruments"][0]["metrics"][0]["value"] == "123"
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    pointer = json.loads((tmp_path / "latest.json").read_text(encoding="utf-8"))
    target = tmp_path / pointer["file"]
    target.write_bytes(target.read_bytes() + b" ")
    with pytest.raises(ValueError, match="hash"):
        store.overview("owner", as_of=NOW)


def test_future_saved_data_is_not_returned_for_past_cutoff(tmp_path):
    store = module().PositioningRuntimeStore(tmp_path)
    store.save([collected("BTCUSDT")], as_of=NOW)
    value = store.overview("owner", as_of=NOW - timedelta(seconds=1))
    assert all(not row["metrics"] for row in value["instruments"])


def test_stale_overview_keeps_metrics_but_marks_expiration(tmp_path):
    store = module().PositioningRuntimeStore(tmp_path)
    store.save([collected("BTCUSDT")], as_of=NOW)
    row = store.overview("owner", as_of=NOW + timedelta(minutes=16))["instruments"][0]
    assert row["metrics"][0]["value"] == "123"
    assert "positioning_snapshot_stale" in row["gaps"]


def test_runtime_collects_once_per_five_minutes_and_persists_rules(tmp_path):
    api = module()
    db = Database(f"sqlite+pysqlite:///{tmp_path / 'runtime.db'}")
    db.create_all()
    clock = [NOW]
    calls = []

    async def sampler(symbol):
        calls.append(symbol)
        return collected(symbol, clock[0])

    runtime = api.PositioningMonitorRuntime(
        db, api.PositioningRuntimeStore(tmp_path / "state"), sampler, clock=lambda: clock[0]
    )
    assert asyncio.run(runtime.tick()) == 12
    assert asyncio.run(runtime.tick()) == 0
    assert calls == ["BTCUSDT", "ETHUSDT"]
    clock[0] += timedelta(minutes=5)
    assert asyncio.run(runtime.tick()) == 12
    with db.session() as session:
        assert session.query(RiskConditionEvaluationRecord).count() == 24
    restarted = api.PositioningMonitorRuntime(
        db, api.PositioningRuntimeStore(tmp_path / "state"), sampler, clock=lambda: clock[0]
    )
    assert asyncio.run(restarted.tick()) == 0
    db.engine.dispose()


def test_collection_error_is_saved_with_durable_unknown_not_dropped(tmp_path):
    api = module()
    db = Database(f"sqlite+pysqlite:///{tmp_path / 'runtime.db'}")
    db.create_all()

    async def broken(symbol):
        raise TimeoutError("explicit-fixture")

    runtime = api.PositioningMonitorRuntime(
        db, api.PositioningRuntimeStore(tmp_path / "state"), broken, clock=lambda: NOW
    )
    assert asyncio.run(runtime.tick()) == 12
    value = runtime.store.overview("owner", as_of=NOW)
    assert all(
        "positioning_collection_failed:TimeoutError" in row["gaps"] for row in value["instruments"]
    )
    with db.session() as session:
        assert session.query(RiskConditionEvaluationRecord).count() == 12
    db.engine.dispose()
