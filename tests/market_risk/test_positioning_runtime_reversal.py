import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from packages.kernel.decision_hub_kernel.application.positioning_runtime import (
    PositioningMonitorRuntime,
    PositioningRuntimeStore,
)
from packages.kernel.decision_hub_kernel.application.risk_monitor import content_hash
from packages.kernel.decision_hub_kernel.persistence.db import Database
from packages.kernel.decision_hub_kernel.persistence.risk_records import RiskAlertRecord


def _fixture(symbol, at, active_state):
    return dict(
        symbol=symbol,
        as_of=at,
        state=active_state,
        crowding={
            "long": 0.94 if active_state == "A" else 0.3,
            "short": 0.96 if active_state == "B" else 0.3,
        },
        metrics=[
            dict(
                venue="binance",
                metric="oi_value",
                value="123",
                status="ok",
                period_end=at,
                fetched_at=at,
                source_url="https://example.test/explicit-independent-fixture",
            )
        ],
        features={"f3": 2.1 if active_state == "A" else -2.1},
        source_times={"binance": at, "okx": at},
        validated_states=("A", "B"),
        input_sha256=content_hash([symbol, at, active_state]),
        gaps=[],
    )


@pytest.mark.parametrize("initial,next_state,new_rule", [("A", "B", "short"), ("B", "A", "long")])
def test_runtime_records_immediate_reverse_episode(tmp_path, initial, next_state, new_rule):
    clock = [datetime(2026, 11, 1, 16, tzinfo=UTC)]
    state = [initial]
    database = Database(f"sqlite+pysqlite:///{tmp_path / 'independent-runtime.sqlite3'}")
    database.create_all()

    async def sampler(symbol):
        return _fixture(
            symbol, clock[0].isoformat(), state[0] if symbol == "BTCUSDT" else "unknown"
        )

    runtime = PositioningMonitorRuntime(
        database, PositioningRuntimeStore(tmp_path / "state"), sampler, clock=lambda: clock[0]
    )
    try:
        assert asyncio.run(runtime.tick()) == 12
        clock[0] += timedelta(minutes=5)
        assert asyncio.run(runtime.tick()) == 12
        with database.session() as session:
            before = session.query(RiskAlertRecord).filter_by(scope_id="positioning:BTCUSDT").all()
            assert len(before) == 1
            assert before[0].closed_at is None
        clock[0] += timedelta(minutes=5)
        state[0] = next_state
        assert asyncio.run(runtime.tick()) == 12
        with database.session() as session:
            rows = session.query(RiskAlertRecord).filter_by(scope_id="positioning:BTCUSDT").all()
            actual = [(row.rule_version, row.closed_at is None) for row in rows]
            assert len(rows) == 2, f"after actual runtime {initial}->{next_state} tick: {actual}"
            assert sum(row.closed_at is None for row in rows) == 1
            assert any(
                row.rule_version == f"positioning.crowding.{new_rule}.high.v1"
                and row.closed_at is None
                for row in rows
            )
    finally:
        database.engine.dispose()
