"""追加链、事务与并发不允许把不明派发转换成第二次提交。"""

import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.events.trigger_models import EventResearchIntent, EventSinkReceipt
from packages.core_v3.events.trigger_storage import append
from packages.core_v3.events.triggers import EventTriggerEngine
from tests.v3.events.test_event_trigger_support import DUE, Sink, policy
from tests.v3.events.test_events_support import environment, ingest


def setup_engine(root: Path, sink: Sink | None = None) -> EventTriggerEngine:
    artifacts, store, spec = environment(root)
    ingest(artifacts, store, spec, DUE - timedelta(minutes=1))
    return EventTriggerEngine(store, policy(spec), sink or Sink())


def test_concurrent_due_ticks_share_one_immutable_intent(tmp_path: Path) -> None:
    engine = setup_engine(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(engine.plan_due, [DUE, DUE]))
    assert results[0] == results[1]
    assert len(engine.history(results[0][0].trigger_id)) == 1


async def test_crash_after_arm_only_reconciles_without_submit(tmp_path: Path) -> None:
    sink = Sink()
    engine = setup_engine(tmp_path, sink)
    intent = engine.plan_due(DUE)[0]
    with engine.states.locked() as db:
        append(db, intent, "armed", DUE)
    resumed = EventTriggerEngine(engine.events, engine.policy, sink)
    result = await resumed.dispatch(intent.trigger_id, DUE + timedelta(days=10))
    assert result.state.status == "armed" and sink.posts == []


class PausingSink(Sink):
    async def submit(self, intent: EventResearchIntent) -> EventSinkReceipt:
        await asyncio.sleep(0)
        return await super().submit(intent)


async def test_concurrent_dispatch_arms_before_only_submit(tmp_path: Path) -> None:
    sink = PausingSink()
    engine = setup_engine(tmp_path, sink)
    intent = engine.plan_due(DUE)[0]
    await asyncio.gather(
        engine.dispatch(intent.trigger_id, DUE), engine.dispatch(intent.trigger_id, DUE)
    )
    assert len(sink.posts) == 1
    assert engine.history(intent.trigger_id)[-1].state.status == "acknowledged"


@pytest.mark.parametrize("table", ["event_trigger_intents", "event_trigger_states"])
@pytest.mark.parametrize("operation", ["UPDATE", "DELETE", "REPLACE"])
def test_trigger_sql_immutability(tmp_path: Path, table: str, operation: str) -> None:
    engine = setup_engine(tmp_path)
    engine.plan_due(DUE)
    with sqlite3.connect(engine.events.db_path) as db:
        statement = {
            "UPDATE": f"UPDATE {table} SET payload_json=payload_json",
            "DELETE": f"DELETE FROM {table}",
            "REPLACE": f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}",
        }[operation]
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(statement)


def test_state_insert_failure_rolls_back_entire_intent(tmp_path: Path) -> None:
    engine = setup_engine(tmp_path)
    with sqlite3.connect(engine.events.db_path) as db:
        db.execute("""CREATE TRIGGER synthetic_fail BEFORE INSERT ON event_trigger_states
                   BEGIN SELECT RAISE(ABORT,'synthetic'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        engine.plan_due(DUE)
    assert engine.all_history() == ()


def test_corrupt_metadata_is_rejected_after_explicit_test_bypass(tmp_path: Path) -> None:
    engine = setup_engine(tmp_path)
    intent = engine.plan_due(DUE)[0]
    with sqlite3.connect(engine.events.db_path) as db:
        db.execute("DROP TRIGGER event_trigger_states_no_update")
        db.execute("UPDATE event_trigger_states SET status='acknowledged'")
    with pytest.raises(CoreError):
        engine.history(intent.trigger_id)
