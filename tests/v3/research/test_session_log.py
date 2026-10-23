"""只用真实临时 SQLite 验证追加日志，样本事件明确合成。"""

import math
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from typing import cast

import pytest
from alembic import command
from alembic.config import Config

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.session_log import EMPTY_PREFIX_HASH, SessionLogStore
from packages.core_v3.research.state_machine import JsonValue


def synthetic(seq: int, **extra: JsonValue) -> dict[str, JsonValue]:
    return {"type": "synthetic/event", "seq": seq, "time": 0, "data": {"synthetic": True, **extra}}


@pytest.fixture
def store(db_path: Path) -> SessionLogStore:
    return SessionLogStore(db_path)


def mismatch(action: object) -> None:
    assert callable(action)
    with pytest.raises(CoreError) as caught:
        action()
    assert caught.value.code == ErrorCode.REPLAY_MISMATCH


def test_591_to_592_normal_growth_preserves_prefix(store: SessionLogStore) -> None:
    first, second = synthetic(591), synthetic(592)
    assert store.append("session", [first]) == 1
    prefix = store.read("session")
    assert prefix[0].sequence == 0 and prefix[0].event_seq == 591
    assert prefix[0].prefix_hash != EMPTY_PREFIX_HASH
    assert prefix[0].logged_at.utcoffset() == UTC.utcoffset(datetime.now(UTC))
    assert store.append("session", [first, second]) == 1
    assert store.read("session")[:1] == prefix
    store.verify_prefix("session", [first, second, synthetic(600)])
    assert len(store.read("session")) == 2


def test_gap_and_unknown_extension_event_are_not_fabricated(store: SessionLogStore) -> None:
    events: list[dict[str, JsonValue]] = [
        {"seq": 0, "type": "plugin/scalar", "data": "opaque extension"},
        {"seq": 7, "type": "plugin/array", "data": [None, True, 3.0]},
    ]
    assert store.append("session", events) == 2
    assert [entry.event_seq for entry in store.read("session")] == [0, 7]
    assert [entry.sequence for entry in store.read("session")] == [0, 1]


def test_repeated_full_history_or_existing_event_is_idempotent(store: SessionLogStore) -> None:
    events = [synthetic(3), synthetic(5)]
    assert store.append("session", events) == 2
    assert store.append("session", events) == 0
    assert store.append("session", [events[0]]) == 0
    assert store.append("session", [events[1], events[1]]) == 0
    store.verify_prefix("session", events)


@pytest.mark.parametrize("change", ["modify", "delete", "replace", "type_change"])
def test_existing_prefix_changes_are_rejected(store: SessionLogStore, change: str) -> None:
    original = [synthetic(1, value=True), synthetic(3)]
    store.append("session", original)
    changed = [dict(event) for event in original]
    if change == "modify":
        changed[0] = synthetic(1, value=False)
    elif change == "type_change":
        changed[0] = synthetic(1, value=1)
    elif change == "delete":
        changed.pop(0)
    else:
        changed[0] = synthetic(0)
    mismatch(lambda: store.verify_prefix("session", changed))
    assert len(store.read("session")) == 2


def test_append_changed_old_event_and_conflicting_duplicate_are_atomic(
    store: SessionLogStore,
) -> None:
    store.append("session", [synthetic(1)])
    before = store.read("session")
    mismatch(lambda: store.append("session", [synthetic(1, altered=True), synthetic(2)]))
    mismatch(lambda: store.append("session", [synthetic(2), synthetic(2, altered=True)]))
    assert store.read("session") == before


@pytest.mark.parametrize("numbers", [[2, 1], [1, 0], [5, 3]])
def test_out_of_order_batch_rejected(store: SessionLogStore, numbers: list[int]) -> None:
    mismatch(lambda: store.append("session", [synthetic(seq) for seq in numbers]))
    assert store.read("session") == ()


def test_unseen_event_cannot_be_inserted_before_existing_max(store: SessionLogStore) -> None:
    store.append("session", [synthetic(1), synthetic(5)])
    mismatch(lambda: store.append("session", [synthetic(3)]))
    assert [entry.event_seq for entry in store.read("session")] == [1, 5]


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "x", "seq": True},
        {"type": "x", "seq": -1},
        {"type": "x", "seq": 1.0},
        {"type": "x", "seq": 2**63},
        {"type": "x"},
        {"type": 3, "seq": 0},
        {"type": "", "seq": 0},
        {"type": "x", "seq": 0, "data": math.inf},
        {"type": "x", "seq": 0, "data": math.nan},
        {"type": "x", "seq": 0, "data": {3: "not-string-key"}},
        {"type": "x", "seq": 0, "data": (1, 2)},
    ],
)
def test_bad_event_or_non_strict_json_is_rejected(
    store: SessionLogStore,
    bad: object,
) -> None:
    mismatch(lambda: store.append("session", [cast(dict[str, JsonValue], bad)]))
    assert store.read("session") == ()


def test_input_and_output_mutation_cannot_change_stored_event(store: SessionLogStore) -> None:
    event = synthetic(1, value=True)
    store.append("session", [event])
    event["data"] = {"value": False}
    entry = store.read("session")[0]
    detached = entry.event
    detached["data"] = {"value": False}
    assert store.read("session")[0].event == synthetic(1, value=True)
    with pytest.raises(FrozenInstanceError):
        entry.__setattr__("sequence", 9)


def test_concurrent_full_history_appends_commit_once(store: SessionLogStore) -> None:
    barrier = Barrier(2)
    events = [synthetic(591), synthetic(592)]

    def append() -> int:
        barrier.wait(timeout=5)
        return store.append("session", events)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(append) for _ in range(2)]
        assert sorted(future.result(timeout=5) for future in futures) == [0, 2]
    assert len(store.read("session")) == 2
    store.verify_prefix("session", events)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE session_log_entries SET event_json = '{}' WHERE session_id = 'session'",
        "DELETE FROM session_log_entries WHERE session_id = 'session'",
        "INSERT OR REPLACE INTO session_log_entries SELECT * FROM session_log_entries",
    ],
)
def test_sql_cannot_update_delete_or_replace(
    db_path: Path, store: SessionLogStore, sql: str
) -> None:
    store.append("session", [synthetic(1)])
    with closing(sqlite3.connect(db_path)) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(sql)
    assert len(store.read("session")) == 1


@pytest.mark.parametrize(
    "column,value",
    [
        ("event_json", "{}"),
        ("event_seq", 2),
        ("sequence", 4),
        ("entry_hash", "0" * 64),
        ("prefix_hash", "0" * 64),
        ("logged_at", "2026-01-01T00:00:00.000000+00:00"),
    ],
)
def test_read_detects_metadata_or_chain_tampering_after_test_bypasses_trigger(
    db_path: Path,
    store: SessionLogStore,
    column: str,
    value: str | int,
) -> None:
    store.append("session", [synthetic(1)])
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("DROP TRIGGER session_log_entries_reject_update")
        connection.execute(f"UPDATE session_log_entries SET {column} = ?", (value,))
    mismatch(lambda: store.read("session"))
    mismatch(lambda: store.verify_prefix("session", [synthetic(1)]))


def test_empty_and_separate_sessions(store: SessionLogStore) -> None:
    assert store.read("absent") == ()
    store.verify_prefix("absent", [synthetic(9)])
    assert store.append("session", []) == 0
    store.append("one", [synthetic(1)])
    store.append("two", [synthetic(1, separate=True)])
    assert store.read("one")[0].prefix_hash != store.read("two")[0].prefix_hash
    mismatch(lambda: store.append("", [synthetic(1)]))


def test_migration_upgrade_creates_same_append_only_schema(tmp_path: Path) -> None:
    database = tmp_path / "migrated.sqlite3"
    config = Config("migrations_v3/alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    command.upgrade(config, "v3_session_logs_006")
    migrated = SessionLogStore(database)
    assert migrated.append("session", [synthetic(591), synthetic(592)]) == 2
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "v3_session_logs_006",
        )
        assert connection.execute("SELECT COUNT(*) FROM session_log_entries").fetchone() == (2,)


def test_second_insert_sql_failure_rolls_back_whole_batch(
    db_path: Path,
    store: SessionLogStore,
) -> None:
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("""CREATE TRIGGER synthetic_abort_second
            BEFORE INSERT ON session_log_entries WHEN NEW.sequence = 1
            BEGIN SELECT RAISE(ABORT, 'synthetic SQL failure'); END""")
    mismatch(lambda: store.append("session", [synthetic(1), synthetic(2)]))
    assert store.read("session") == ()
    with closing(sqlite3.connect(db_path)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM session_log_entries").fetchone() == (0,)


def test_int64_sequence_boundary_does_not_limit_json_payload_integer(
    store: SessionLogStore,
) -> None:
    event = synthetic(2**63 - 1, large_integer=2**100)
    assert store.append("session", [event]) == 1
    assert store.read("session")[0].event == event
