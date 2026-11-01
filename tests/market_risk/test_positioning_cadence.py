from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apps.hub_worker.positioning_tick import install_positioning_on_realtime
from packages.kernel.decision_hub_kernel.application.positioning_runtime import (
    PositioningMonitorRuntime,
    PositioningRuntimeStore,
)
from packages.kernel.decision_hub_kernel.persistence.db import Database
from packages.kernel.decision_hub_kernel.persistence.risk_records import (
    RiskConditionEvaluationRecord,
)

NOW = datetime(2026, 11, 2, 12, tzinfo=UTC)


class VirtualTime:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleepers: list[tuple[float, asyncio.Future[None]]] = []

    async def sleep(self, seconds: float) -> None:
        future = asyncio.get_running_loop().create_future()
        self.sleepers.append((self.now + seconds, future))
        await future

    async def advance(self, seconds: float) -> None:
        self.now = seconds
        for due, future in list(self.sleepers):
            if due <= self.now and not future.done():
                future.set_result(None)
        for _ in range(12):
            await asyncio.sleep(0)


class NormalOwnerCase:
    def __init__(self) -> None:
        self.clock = VirtualTime()
        self.starts: list[float] = []
        self.spot: list[float] = []
        self.joined: list[str] = []
        self.realtime = SimpleNamespace(
            scheduler=SimpleNamespace(risk_enhancement_tick=self.old_callback),
            run_forever=self.old_forever,
        )

    async def old_callback(self) -> int:
        self.spot.append(self.clock.now)
        return 2

    async def old_forever(self, interval: float) -> None:
        try:
            while True:
                await self.realtime.scheduler.risk_enhancement_tick()
                await self.clock.sleep(60)
        finally:
            self.joined.append("original")

    async def tick(self) -> int:
        self.starts.append(self.clock.now)
        try:
            await self.clock.sleep(10)
            if len(self.starts) == 2:
                raise ValueError("explicit_second_tick_failure")
            return 12
        finally:
            self.joined.append("tick")

    async def check(self) -> None:
        unused_database: Any = object()
        install_positioning_on_realtime(
            self.realtime,
            unused_database,
            runtime=self,
            monotonic=lambda: self.clock.now,
            sleep=self.clock.sleep,
        )
        owner = asyncio.create_task(self.realtime.run_forever(5))
        await self.clock.advance(0)
        for second in (10, 60, 120, 180, 240, 300, 310, 360, 420, 480, 540, 600):
            await self.clock.advance(second)
        assert self.starts == [0, 300, 600]
        assert self.spot == list(range(0, 601, 60))
        assert not owner.done()
        assert self.realtime.scheduler._positioning_last_report["status"] == "failed"
        owner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await owner
        assert "original" in self.joined and self.joined.count("tick") == 3
        assert all(task is asyncio.current_task() or task.done() for task in asyncio.all_tasks())


def test_normal_owner_runs_each_300s_without_changing_old_60s_lane_or_leaking_tasks(
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("DECISION_HUB_POSITIONING_ENABLED", "1")
    asyncio.run(NormalOwnerCase().check())


def captured(symbol: str, at: datetime) -> dict[str, Any]:
    return dict(
        symbol=symbol,
        as_of=at.isoformat(),
        features={},
        state="unknown",
        crowding=dict(long=None, short=None),
        metrics=[
            dict(
                venue="binance",
                metric="oi_value",
                value="1",
                status="ok",
                period_end=at.isoformat(),
                fetched_at=at.isoformat(),
                source_url="https://example.test/explicit-cadence-fixture",
            )
        ],
        source_times=dict(binance=at.isoformat(), okx=at.isoformat()),
        input_sha256="a" * 64,
        gaps=[],
    )


def test_runtime_real_collection_start_is_separate_and_faster_next_io_still_writes_12(
    tmp_path: Path,
) -> None:
    clock = [NOW]
    work = [10.0]
    waits = []
    starts = []

    async def sampler(symbol: str) -> dict[str, Any]:
        starts.append((symbol, clock[0]))
        clock[0] += timedelta(seconds=work[0])
        return captured(symbol, clock[0])

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        clock[0] += timedelta(seconds=seconds)

    db = Database("sqlite+pysqlite:///" + (tmp_path / "db.sqlite3").as_posix())
    db.create_all()
    runtime = PositioningMonitorRuntime(
        db,
        PositioningRuntimeStore(tmp_path / "state"),
        sampler,
        clock=lambda: clock[0],
        sleep=sleep,
    )
    assert asyncio.run(runtime.tick()) == 12
    first = runtime.store.record()
    assert first is not None
    assert first["collection_started_at"] == NOW.isoformat()
    assert first["as_of"] == (NOW + timedelta(seconds=20)).isoformat()
    clock[0] = NOW + timedelta(seconds=300)
    work[0] = 5
    assert asyncio.run(runtime.scheduled_tick()) == 12
    second = runtime.store.record()
    assert second is not None
    assert second["collection_started_at"] == (NOW + timedelta(seconds=300)).isoformat()
    assert clock[0] >= NOW + timedelta(seconds=320)
    assert waits and sum(waits) == pytest.approx(10)
    with db.session() as session:
        assert session.query(RiskConditionEvaluationRecord).count() == 24
    db.engine.dispose()


def test_scheduled_runtime_restarts_old_snapshot_and_frozen_clock_fails_finitely(
    tmp_path: Path,
) -> None:
    clock = [NOW]
    waits = []

    async def sampler(symbol: str) -> dict[str, Any]:
        return captured(symbol, clock[0])

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    db = Database("sqlite+pysqlite:///" + (tmp_path / "db.sqlite3").as_posix())
    db.create_all()
    store = PositioningRuntimeStore(tmp_path / "state")
    store.save([], as_of=NOW)
    clock[0] += timedelta(seconds=299)
    runtime = PositioningMonitorRuntime(db, store, sampler, clock=lambda: clock[0], sleep=sleep)
    with pytest.raises(ValueError, match="clock"):
        asyncio.run(runtime.scheduled_tick())
    assert waits == [1]
    assert asyncio.run(runtime.tick()) == 0
    clock[0] = NOW + timedelta(seconds=300)
    assert asyncio.run(runtime.scheduled_tick()) == 12
    db.engine.dispose()


def test_clock_cannot_regress_inside_completed_collection_window(tmp_path: Path) -> None:
    clock = [NOW + timedelta(seconds=10)]

    async def sampler(symbol: str) -> dict[str, Any]:
        return captured(symbol, clock[0])

    db = Database("sqlite+pysqlite:///" + (tmp_path / "db.sqlite3").as_posix())
    db.create_all()
    store = PositioningRuntimeStore(tmp_path / "state")
    store.save([], as_of=NOW + timedelta(seconds=20), collection_started_at=NOW)
    runtime = PositioningMonitorRuntime(db, store, sampler, clock=lambda: clock[0])
    with pytest.raises(ValueError, match="clock_regressed"):
        asyncio.run(runtime.tick())
    db.engine.dispose()
