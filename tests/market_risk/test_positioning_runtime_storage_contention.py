"""SQLite contention, expiry and cleanup behavior against the real kernel APIs."""

from __future__ import annotations

import asyncio
import importlib
import time
from datetime import UTC, datetime
from pathlib import Path

from packages.kernel.decision_hub_kernel.persistence.db import Database
from packages.kernel.decision_hub_kernel.persistence.risk_records import (
    RiskConditionEvaluationRecord,
)


def collected(symbol):
    now = datetime.now(UTC)
    return dict(
        symbol=symbol,
        as_of=now.isoformat(),
        features={},
        state="unknown",
        crowding={"long": None, "short": None},
        metrics=[
            dict(
                venue="binance",
                metric="oi_value",
                value="123",
                status="ok",
                period_end=now.isoformat(),
                fetched_at=now.isoformat(),
                source_url="https://example.test/explicit-offline-fixture",
            )
        ],
        source_times={"binance": now.isoformat(), "okx": now.isoformat()},
        gaps=["explicit_offline_fixture"],
        input_sha256="a" * 64,
    )


def make_runtime(db, path):
    module = importlib.import_module(
        "packages.kernel.decision_hub_kernel.application.positioning_runtime"
    )

    async def sampler(symbol):
        return collected(symbol)

    return module.PositioningMonitorRuntime(db, module.PositioningRuntimeStore(path), sampler)


async def exercise(db, runtime):
    holder = db.engine.connect()
    holder.exec_driver_sql("BEGIN IMMEDIATE")
    released = []

    async def release():
        await asyncio.sleep(0.2)
        holder.rollback()
        released.append(True)

    task = asyncio.create_task(release())
    started = time.perf_counter()
    try:
        count = await runtime.tick()
    finally:
        await task
        holder.close()
    assert released == [True] and task.done()
    assert count == 12
    assert time.perf_counter() - started < 1.5, (
        "Initial BEGIN must yield instead of blocking the loop5000ms"
    )
    with db.session() as session:
        assert session.query(RiskConditionEvaluationRecord).count() == 12


def test_actual_runtime_initial_writer_contention_yields_without_orphan(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("DECISION_HUB_DATA_DIR", str(tmp_path / "private-data"))
    db = Database("sqlite+pysqlite:///" + (tmp_path / "private.sqlite3").as_posix())
    db.create_all()
    try:
        asyncio.run(exercise(db, make_runtime(db, tmp_path / "snapshots")))
    finally:
        db.engine.dispose()
