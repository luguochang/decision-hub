"""本地持久队列；受理 ID 复用研究 ID，工作进程在 OS 锁内领取与接管。"""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import cast
from uuid import UUID

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import DEFAULT_DB_PATH
from packages.core_v3.research.state_machine import utc_text

SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS research_requests (
        request_id TEXT NOT NULL PRIMARY KEY,
        symbol TEXT NOT NULL CHECK (symbol IN ('BTC-USDT-PERP', 'ETH-USDT-PERP')),
        horizon TEXT NOT NULL CHECK (horizon IN ('4h', '24h', '72h')),
        status TEXT NOT NULL CHECK (status IN ('queued', 'active', 'waiting', 'settled')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        error_code TEXT,
        error_reason TEXT
    )""",
    """CREATE TRIGGER IF NOT EXISTS research_requests_reject_duplicate
    BEFORE INSERT ON research_requests
    WHEN EXISTS (SELECT 1 FROM research_requests WHERE request_id = NEW.request_id)
    BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""",
    """CREATE TRIGGER IF NOT EXISTS research_requests_freeze_inputs
    BEFORE UPDATE ON research_requests
    WHEN NEW.request_id IS NOT OLD.request_id OR NEW.symbol IS NOT OLD.symbol
        OR NEW.horizon IS NOT OLD.horizon OR NEW.created_at IS NOT OLD.created_at
    BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""",
    """CREATE TRIGGER IF NOT EXISTS research_requests_reject_delete
    BEFORE DELETE ON research_requests
    BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""",
)
_COLUMNS = "request_id, symbol, horizon, status, created_at, updated_at, error_code, error_reason"
type RequestRow = tuple[str, str, str, str, str, str, str | None, str | None]


class RequestStatus(StrEnum):
    QUEUED = "queued"
    ACTIVE = "active"
    WAITING = "waiting"
    SETTLED = "settled"


@dataclass(frozen=True)
class ResearchRequest:
    request_id: str
    symbol: str
    horizon: str
    status: RequestStatus
    created_at: datetime
    updated_at: datetime
    error_code: ErrorCode | None
    error_reason: str | None


def _decode(row: RequestRow) -> ResearchRequest:
    return ResearchRequest(
        row[0],
        row[1],
        row[2],
        RequestStatus(row[3]),
        datetime.fromisoformat(row[4]),
        datetime.fromisoformat(row[5]),
        ErrorCode(row[6]) if row[6] else None,
        row[7],
    )


def _load(db: sqlite3.Connection, request_id: str) -> ResearchRequest | None:
    row = cast(
        RequestRow | None,
        db.execute(
            f"SELECT {_COLUMNS} FROM research_requests WHERE request_id = ?", (request_id,)
        ).fetchone(),
    )
    return _decode(row) if row is not None else None


def _invalid(request_id: str, reason: str) -> CoreError:
    return CoreError(
        ErrorCode.STAGE_TRANSITION_INVALID,
        "研究请求不存在或状态不允许此操作。",
        request_id=request_id,
        reason=reason,
    )


class RequestStore:
    def __init__(
        self,
        db_path: Path = DEFAULT_DB_PATH,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.db_path = db_path.resolve()
        self.clock = clock
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            for statement in SCHEMA_STATEMENTS:
                db.execute(statement)

    def enqueue(self, request_id: str, symbol: str, horizon: str) -> tuple[ResearchRequest, bool]:
        request_id = str(UUID(request_id))
        if symbol not in ("BTC-USDT-PERP", "ETH-USDT-PERP") or horizon not in ("4h", "24h", "72h"):
            raise ValueError("当前支持 BTC/ETH 永续的 4h、24h、72h 研究。")
        now = utc_text(self.clock())
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = _load(db, request_id)
            if existing is not None:
                if (existing.symbol, existing.horizon) != (symbol, horizon):
                    raise _invalid(request_id, "request_conflict")
                return existing, False
            db.execute(
                f"INSERT INTO research_requests ({_COLUMNS}) VALUES (?,?,?,?,?,?,?,?)",
                (request_id, symbol, horizon, RequestStatus.QUEUED, now, now, None, None),
            )
            result = _load(db, request_id)
            assert result is not None
            return result, True

    def get(self, request_id: str) -> ResearchRequest | None:
        with closing(sqlite3.connect(self.db_path)) as db:
            return _load(db, request_id)

    def claim_next(self, *, include_waiting: bool = False) -> ResearchRequest | None:
        """调用方须持有全局 worker 锁；waiting 只在显式恢复时再次领取。"""
        statuses = ("active", "queued", "waiting") if include_waiting else ("active", "queued")
        placeholders = ",".join("?" for _ in statuses)
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = cast(
                tuple[str] | None,
                db.execute(
                    f"SELECT request_id FROM research_requests WHERE status IN ({placeholders}) "
                    "ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, "
                    "created_at, rowid LIMIT 1",
                    statuses,
                ).fetchone(),
            )
            if row is None:
                return None
            db.execute(
                "UPDATE research_requests SET status = 'active', updated_at = ?, "
                "error_code = NULL, error_reason = NULL WHERE request_id = ?",
                (utc_text(self.clock()), row[0]),
            )
            return _load(db, row[0])

    def mark_waiting(self, request_id: str, reason: str) -> ResearchRequest:
        return self._finish(request_id, RequestStatus.WAITING, None, reason)

    def settle(
        self,
        request_id: str,
        *,
        error_code: ErrorCode | None = None,
        error_reason: str | None = None,
    ) -> ResearchRequest:
        return self._finish(request_id, RequestStatus.SETTLED, error_code, error_reason)

    def _finish(
        self, request_id: str, status: RequestStatus, code: ErrorCode | None, reason: str | None
    ) -> ResearchRequest:
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = _load(db, request_id)
            if row is None or row.status is not RequestStatus.ACTIVE:
                raise _invalid(request_id, "request_not_active")
            db.execute(
                "UPDATE research_requests SET status=?, updated_at=?, error_code=?, "
                "error_reason=? WHERE request_id=?",
                (status, utc_text(self.clock()), code, reason, request_id),
            )
            updated = _load(db, request_id)
            assert updated is not None
            return updated
