"""把正常增长的原生会话历史保存为不可修改的本地前缀哈希链。"""

import hashlib
import json
import math
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import DEFAULT_DB_PATH
from packages.core_v3.research.state_machine import JsonValue

EMPTY_PREFIX_HASH = hashlib.sha256(b"").hexdigest()
SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS session_log_entries (
        session_id TEXT NOT NULL,
        sequence INTEGER NOT NULL CHECK (sequence >= 0),
        event_seq INTEGER NOT NULL CHECK (event_seq >= 0),
        event_json TEXT NOT NULL,
        entry_hash TEXT NOT NULL CHECK (length(entry_hash) = 64),
        prefix_hash TEXT NOT NULL CHECK (length(prefix_hash) = 64),
        logged_at TEXT NOT NULL,
        PRIMARY KEY (session_id, sequence),
        UNIQUE (session_id, event_seq)
    )""",
    """CREATE TRIGGER IF NOT EXISTS session_log_entries_reject_duplicate
    BEFORE INSERT ON session_log_entries
    WHEN EXISTS (SELECT 1 FROM session_log_entries WHERE session_id = NEW.session_id
        AND (sequence = NEW.sequence OR event_seq = NEW.event_seq))
    BEGIN SELECT RAISE(ABORT, 'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS session_log_entries_reject_update
    BEFORE UPDATE ON session_log_entries
    BEGIN SELECT RAISE(ABORT, 'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS session_log_entries_reject_delete
    BEFORE DELETE ON session_log_entries
    BEGIN SELECT RAISE(ABORT, 'replay_mismatch'); END""",
)

type LogRow = tuple[str, int, int, str, str, str, str]


def _mismatch(reason: str) -> CoreError:
    return CoreError(
        ErrorCode.REPLAY_MISMATCH, "会话日志的既有前缀或追加顺序不一致。", reason=reason
    )


def _strict_json(value: object) -> bool:
    if value is None or isinstance(value, (str, bool, int)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, list):
        return all(_strict_json(item) for item in cast(list[object], value))
    if isinstance(value, dict):
        return all(
            isinstance(key, str) and _strict_json(item)
            for key, item in cast(dict[object, object], value).items()
        )
    return False


def _canonical(value: object) -> str:
    try:
        if not _strict_json(value):
            raise ValueError("not strict JSON")
        text = json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        )
        text.encode("utf-8")
        return text
    except (ValueError, TypeError, RecursionError, UnicodeError) as error:
        raise _mismatch("invalid_json") from error


def _event(value: object) -> tuple[int, str]:
    if not isinstance(value, dict):
        raise _mismatch("event_not_object")
    event = cast(dict[str, JsonValue], value)
    seq, kind = event.get("seq"), event.get("type")
    if not isinstance(seq, int) or isinstance(seq, bool) or not 0 <= seq <= 2**63 - 1:
        raise _mismatch("invalid_event_sequence")
    if not isinstance(kind, str) or not kind:
        raise _mismatch("invalid_event_type")
    return seq, _canonical(event)


def _batch(events: Sequence[dict[str, JsonValue]]) -> list[tuple[int, str]]:
    result: list[tuple[int, str]] = []
    for event in events:
        item = _event(event)
        if result and item[0] < result[-1][0]:
            raise _mismatch("unordered_input")
        if result and item[0] == result[-1][0]:
            if item[1] != result[-1][1]:
                raise _mismatch("conflicting_duplicate")
            continue
        result.append(item)
    return result


def _entry_hash(
    session_id: str, sequence: int, event_seq: int, event_json: str, logged_at: str
) -> str:
    payload = {
        "session_id": session_id,
        "sequence": sequence,
        "event_seq": event_seq,
        "event_json": event_json,
        "logged_at": logged_at,
    }
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _prefix_hash(previous: str, entry_hash: str) -> str:
    return hashlib.sha256((previous + entry_hash).encode("ascii")).hexdigest()


@dataclass(frozen=True)
class SessionLogEntry:
    session_id: str
    sequence: int
    event_seq: int
    event_json: str
    entry_hash: str
    prefix_hash: str
    logged_at: datetime

    @property
    def event(self) -> dict[str, JsonValue]:
        return cast(dict[str, JsonValue], json.loads(self.event_json))


def _decode(row: LogRow, session_id: str, index: int, previous: str) -> SessionLogEntry:
    stored_id, sequence, event_seq, event_json, entry_hash, prefix_hash, logged_at = row
    try:
        instant = datetime.fromisoformat(logged_at)
        decoded = cast(object, json.loads(event_json))
        seq, encoded = _event(decoded)
        if (
            stored_id != session_id
            or type(sequence) is not int
            or sequence != index
            or type(event_seq) is not int
            or event_seq != seq
            or encoded != event_json
            or instant.tzinfo is None
            or instant.utcoffset() != UTC.utcoffset(instant)
            or instant.isoformat(timespec="microseconds") != logged_at
            or entry_hash != _entry_hash(stored_id, sequence, event_seq, event_json, logged_at)
            or prefix_hash != _prefix_hash(previous, entry_hash)
        ):
            raise _mismatch("stored_chain_invalid")
        return SessionLogEntry(
            stored_id, sequence, event_seq, event_json, entry_hash, prefix_hash, instant
        )
    except (ValueError, TypeError, RecursionError, UnicodeError) as error:
        raise _mismatch("stored_chain_invalid") from error


class SessionLogStore:
    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = db_path.resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("PRAGMA journal_mode=WAL")
            for statement in SCHEMA_STATEMENTS:
                connection.execute(statement)

    def append(self, session_id: str, events: Sequence[dict[str, JsonValue]]) -> int:
        self._session_id(session_id)
        batch = _batch(events)
        try:
            with closing(sqlite3.connect(self.db_path)) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                entries = self._read(connection, session_id)
                old = {entry.event_seq: entry.event_json for entry in entries}
                previous = entries[-1].prefix_hash if entries else EMPTY_PREFIX_HASH
                maximum = entries[-1].event_seq if entries else -1
                count = 0
                for event_seq, event_json in batch:
                    if event_seq in old:
                        if old[event_seq] != event_json:
                            raise _mismatch("existing_event_changed")
                        continue
                    if event_seq <= maximum:
                        raise _mismatch("event_inserted_in_prefix")
                    logged_at = datetime.now(UTC).isoformat(timespec="microseconds")
                    sequence = len(entries) + count
                    digest = _entry_hash(session_id, sequence, event_seq, event_json, logged_at)
                    previous = _prefix_hash(previous, digest)
                    connection.execute(
                        "INSERT INTO session_log_entries VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (session_id, sequence, event_seq, event_json, digest, previous, logged_at),
                    )
                    maximum = event_seq
                    count += 1
                return count
        except sqlite3.IntegrityError as error:
            raise _mismatch("sql_append_conflict") from error

    def read(self, session_id: str) -> tuple[SessionLogEntry, ...]:
        self._session_id(session_id)
        with closing(sqlite3.connect(self.db_path)) as connection:
            return self._read(connection, session_id)

    def verify_prefix(self, session_id: str, events: Sequence[dict[str, JsonValue]]) -> None:
        """events 必须为重建的完整历史；最新一页不能作为完整前缀传入。"""
        batch = _batch(events)
        entries = self.read(session_id)
        if len(batch) < len(entries):
            raise _mismatch("remote_history_shortened")
        for entry, (event_seq, event_json) in zip(entries, batch, strict=False):
            if entry.event_seq != event_seq or entry.event_json != event_json:
                raise _mismatch("remote_prefix_changed")

    @staticmethod
    def _read(connection: sqlite3.Connection, session_id: str) -> tuple[SessionLogEntry, ...]:
        rows = cast(
            list[LogRow],
            connection.execute(
                "SELECT session_id, sequence, event_seq, event_json, entry_hash, "
                "prefix_hash, logged_at "
                "FROM session_log_entries WHERE session_id = ? ORDER BY sequence",
                (session_id,),
            ).fetchall(),
        )
        previous = EMPTY_PREFIX_HASH
        entries: list[SessionLogEntry] = []
        for index, row in enumerate(rows):
            entry = _decode(row, session_id, index, previous)
            if entries and entry.event_seq <= entries[-1].event_seq:
                raise _mismatch("stored_event_order_invalid")
            entries.append(entry)
            previous = entry.prefix_hash
        return tuple(entries)

    @staticmethod
    def _session_id(value: object) -> None:
        if not isinstance(value, str) or not value.strip():
            raise _mismatch("invalid_session_id")
