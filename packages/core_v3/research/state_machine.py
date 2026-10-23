"""持久化研究生命周期与阶段检查点，为后续主循环保留恢复依据。"""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import cast

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import DEFAULT_DB_PATH

type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]
type RunRow = tuple[str, str, str, str, str, str | None, str | None, str, str | None, str, str, int]

SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS research_runs (
        run_id TEXT NOT NULL PRIMARY KEY,
        symbol TEXT NOT NULL CHECK (symbol IN ('BTC-USDT-PERP', 'ETH-USDT-PERP')),
        horizon TEXT NOT NULL CHECK (horizon IN ('4h', '24h', '72h')),
        as_of TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN (
            'idle', 'running', 'published', 'failed', 'cancelled')),
        stage TEXT CHECK (stage IN (
            'prepare', 'evidence', 'forecast', 'plan', 'review', 'publish', 'done', 'failed')),
        last_active_stage TEXT CHECK (last_active_stage IN (
            'prepare', 'evidence', 'forecast', 'plan', 'review', 'publish')),
        checkpoint_json TEXT NOT NULL,
        error_code TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        version INTEGER NOT NULL CHECK (version >= 0)
    )""",
    """CREATE TRIGGER IF NOT EXISTS research_runs_reject_duplicate
    BEFORE INSERT ON research_runs
    WHEN EXISTS (SELECT 1 FROM research_runs WHERE run_id = NEW.run_id)
    BEGIN
        SELECT RAISE(ABORT, 'stage_transition_invalid');
    END""",
    """CREATE TRIGGER IF NOT EXISTS research_runs_freeze_inputs
    BEFORE UPDATE ON research_runs
    WHEN NEW.run_id IS NOT OLD.run_id OR NEW.symbol IS NOT OLD.symbol
        OR NEW.horizon IS NOT OLD.horizon OR NEW.as_of IS NOT OLD.as_of
        OR NEW.created_at IS NOT OLD.created_at
    BEGIN
        SELECT RAISE(ABORT, 'stage_transition_invalid');
    END""",
)
_COLUMNS = (
    "run_id, symbol, horizon, as_of, state, stage, last_active_stage, "
    "checkpoint_json, error_code, created_at, updated_at, version"
)


class ResearchStage(StrEnum):
    PREPARE = "prepare"
    EVIDENCE = "evidence"
    FORECAST = "forecast"
    PLAN = "plan"
    REVIEW = "review"
    PUBLISH = "publish"
    DONE = "done"
    FAILED = "failed"


class ResearchState(StrEnum):
    IDLE = "idle"
    RUNNING = "running"
    PUBLISHED = "published"
    FAILED = "failed"
    CANCELLED = "cancelled"


NEXT_STAGE = {
    None: ResearchStage.PREPARE,
    ResearchStage.PREPARE: ResearchStage.EVIDENCE,
    ResearchStage.EVIDENCE: ResearchStage.FORECAST,
    ResearchStage.FORECAST: ResearchStage.PLAN,
    ResearchStage.PLAN: ResearchStage.REVIEW,
    ResearchStage.REVIEW: ResearchStage.PUBLISH,
    ResearchStage.PUBLISH: ResearchStage.DONE,
}


@dataclass(frozen=True)
class ResearchRun:
    run_id: str
    symbol: str
    horizon: str
    as_of: datetime
    state: ResearchState
    stage: ResearchStage | None
    last_active_stage: ResearchStage | None
    checkpoint: dict[str, JsonValue]
    error_code: ErrorCode | None
    created_at: datetime
    updated_at: datetime
    version: int


def utc_text(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("研究时点必须携带时区，使用 UTC 存储。")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def checkpoint_text(checkpoint: object) -> str:
    if not isinstance(checkpoint, dict):
        raise ValueError("检查点必须是 JSON 对象。")
    return json.dumps(
        checkpoint, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _decode(row: RunRow) -> ResearchRun:
    return ResearchRun(
        run_id=row[0],
        symbol=row[1],
        horizon=row[2],
        as_of=datetime.fromisoformat(row[3]),
        state=ResearchState(row[4]),
        stage=ResearchStage(row[5]) if row[5] is not None else None,
        last_active_stage=ResearchStage(row[6]) if row[6] is not None else None,
        checkpoint=cast(dict[str, JsonValue], json.loads(row[7])),
        error_code=ErrorCode(row[8]) if row[8] is not None else None,
        created_at=datetime.fromisoformat(row[9]),
        updated_at=datetime.fromisoformat(row[10]),
        version=row[11],
    )


def invalid_transition(run_id: str) -> CoreError:
    return CoreError(
        ErrorCode.STAGE_TRANSITION_INVALID,
        "研究不存在、已结束、版本过期或阶段流转不合法。",
        run_id=run_id,
    )


def load_run(connection: sqlite3.Connection, run_id: str) -> ResearchRun | None:
    row = cast(
        RunRow | None,
        connection.execute(
            f"SELECT {_COLUMNS} FROM research_runs WHERE run_id = ?", (run_id,)
        ).fetchone(),
    )
    return _decode(row) if row is not None else None


def active_run(connection: sqlite3.Connection, run_id: str, expected_version: int) -> ResearchRun:
    run = load_run(connection, run_id)
    if (
        run is None
        or run.version != expected_version
        or run.state not in (ResearchState.IDLE, ResearchState.RUNNING)
    ):
        raise invalid_transition(run_id)
    return run


def update_run(
    connection: sqlite3.Connection,
    run: ResearchRun,
    state: ResearchState,
    stage: ResearchStage | None,
    checkpoint: str,
    error_code: ErrorCode | None = None,
) -> ResearchRun:
    last_active = stage if stage in NEXT_STAGE else run.last_active_stage
    cursor = connection.execute(
        "UPDATE research_runs SET state = ?, stage = ?, last_active_stage = ?, "
        "checkpoint_json = ?, error_code = ?, updated_at = ?, version = version + 1 "
        "WHERE run_id = ? AND version = ?",
        (
            state,
            stage,
            last_active,
            checkpoint,
            error_code,
            utc_text(datetime.now(UTC)),
            run.run_id,
            run.version,
        ),
    )
    if cursor.rowcount != 1:
        raise invalid_transition(run.run_id)
    updated = load_run(connection, run.run_id)
    if updated is None:
        raise invalid_transition(run.run_id)
    return updated


class ResearchStore:
    """每次调用独立事务；版本校验使迟到的工作进程不能覆盖已保存检查点。"""

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = db_path.resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("PRAGMA journal_mode=WAL")
            for statement in SCHEMA_STATEMENTS:
                connection.execute(statement)

    def create_run(self, run_id: str, symbol: str, horizon: str, as_of: datetime) -> ResearchRun:
        if not run_id.strip():
            raise ValueError("研究 ID 不能为空。")
        if symbol not in ("BTC-USDT-PERP", "ETH-USDT-PERP") or horizon not in ("4h", "24h", "72h"):
            raise ValueError("研究仅支持 BTC/ETH 永续与 4h/24h/72h 期限。")
        frozen_as_of = utc_text(as_of)
        now = utc_text(datetime.now(UTC))
        try:
            with closing(sqlite3.connect(self.db_path)) as connection, connection:
                connection.execute(
                    f"INSERT INTO research_runs ({_COLUMNS}) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        run_id,
                        symbol,
                        horizon,
                        frozen_as_of,
                        ResearchState.IDLE,
                        None,
                        None,
                        "{}",
                        None,
                        now,
                        now,
                        0,
                    ),
                )
                run = load_run(connection, run_id)
                if run is None:
                    raise invalid_transition(run_id)
                return run
        except sqlite3.IntegrityError as error:
            if str(error) != ErrorCode.STAGE_TRANSITION_INVALID.value:
                raise
            raise invalid_transition(run_id) from error

    def get_run(self, run_id: str) -> ResearchRun | None:
        with closing(sqlite3.connect(self.db_path)) as connection:
            return load_run(connection, run_id)

    def transition(
        self,
        run_id: str,
        next_stage: ResearchStage,
        checkpoint: dict[str, JsonValue],
        expected_version: int,
    ) -> ResearchRun:
        encoded = checkpoint_text(checkpoint)
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            run = active_run(connection, run_id, expected_version)
            if NEXT_STAGE.get(run.stage) is not next_stage and not (
                run.stage is ResearchStage.REVIEW and next_stage is ResearchStage.EVIDENCE
            ):
                raise invalid_transition(run_id)
            state = (
                ResearchState.PUBLISHED
                if next_stage is ResearchStage.DONE
                else ResearchState.RUNNING
            )
            return update_run(connection, run, state, next_stage, encoded)

    def fail(self, run_id: str, error: CoreError, expected_version: int) -> ResearchRun:
        return self._terminate(run_id, ResearchState.FAILED, error.code, expected_version)

    def save_checkpoint(
        self, run_id: str, checkpoint: dict[str, JsonValue], expected_version: int
    ) -> ResearchRun:
        encoded = checkpoint_text(checkpoint)
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            run = active_run(connection, run_id, expected_version)
            if run.state is not ResearchState.RUNNING:
                raise invalid_transition(run_id)
            return update_run(connection, run, run.state, run.stage, encoded)

    def resume_failed(self, run_id: str, expected_version: int) -> ResearchRun:
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            run = load_run(connection, run_id)
            if (
                run is None
                or run.version != expected_version
                or run.state is not ResearchState.FAILED
            ):
                raise invalid_transition(run_id)
            state = (
                ResearchState.RUNNING if run.last_active_stage is not None else ResearchState.IDLE
            )
            return update_run(
                connection, run, state, run.last_active_stage, checkpoint_text(run.checkpoint)
            )

    def cancel(self, run_id: str, expected_version: int) -> ResearchRun:
        return self._terminate(
            run_id, ResearchState.CANCELLED, ErrorCode.DSH_SESSION_CANCELLED, expected_version
        )

    def _terminate(
        self, run_id: str, state: ResearchState, code: ErrorCode, expected_version: int
    ) -> ResearchRun:
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            run = active_run(connection, run_id, expected_version)
            stage = ResearchStage.FAILED if state is ResearchState.FAILED else run.stage
            return update_run(connection, run, state, stage, checkpoint_text(run.checkpoint), code)
