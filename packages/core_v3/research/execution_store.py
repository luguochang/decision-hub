"""阶段 attempt 与研究流转同库提交，检查点只保留于 research_runs。"""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, cast
from uuid import uuid4

from packages.core_v3.errors import CoreError
from packages.core_v3.research.state_machine import (
    NEXT_STAGE,
    JsonValue,
    ResearchRun,
    ResearchStage,
    ResearchState,
    ResearchStore,
    active_run,
    checkpoint_text,
    invalid_transition,
    load_run,
    update_run,
    utc_text,
)

type AttemptMode = Literal["execute", "resume"]
type AttemptStatus = Literal["executing", "completed", "failed", "cancelled", "superseded"]
type AttemptRow = tuple[str, str, str, str, str, str | None, str, str | None, str | None]

SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS research_stage_attempts (
        attempt_id TEXT PRIMARY KEY NOT NULL,
        run_id TEXT NOT NULL REFERENCES research_runs(run_id),
        stage TEXT NOT NULL CHECK (stage IN (
            'prepare','evidence','forecast','plan','review','publish')),
        mode TEXT NOT NULL CHECK (mode IN ('execute','resume')),
        status TEXT NOT NULL CHECK (status IN (
            'executing','completed','failed','cancelled','superseded')),
        previous_attempt_id TEXT REFERENCES research_stage_attempts(attempt_id),
        started_at TEXT NOT NULL,
        finished_at TEXT,
        error_code TEXT
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS research_one_active_attempt
        ON research_stage_attempts(run_id) WHERE status = 'executing'""",
    """CREATE TRIGGER IF NOT EXISTS research_attempts_reject_duplicate
    BEFORE INSERT ON research_stage_attempts
    WHEN EXISTS (SELECT 1 FROM research_stage_attempts WHERE attempt_id = NEW.attempt_id)
    BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""",
    """CREATE TRIGGER IF NOT EXISTS research_attempts_freeze_identity
    BEFORE UPDATE ON research_stage_attempts
    WHEN NEW.attempt_id IS NOT OLD.attempt_id OR NEW.run_id IS NOT OLD.run_id
        OR NEW.stage IS NOT OLD.stage OR NEW.mode IS NOT OLD.mode
        OR NEW.previous_attempt_id IS NOT OLD.previous_attempt_id
        OR NEW.started_at IS NOT OLD.started_at OR OLD.status != 'executing'
    BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""",
    """CREATE TRIGGER IF NOT EXISTS research_attempts_reject_delete
    BEFORE DELETE ON research_stage_attempts
    BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""",
)
_COLUMNS = (
    "attempt_id, run_id, stage, mode, status, previous_attempt_id, "
    "started_at, finished_at, error_code"
)


@dataclass(frozen=True)
class StageAttempt:
    attempt_id: str
    run_id: str
    stage: ResearchStage
    mode: AttemptMode
    status: AttemptStatus
    previous_attempt_id: str | None
    started_at: datetime
    finished_at: datetime | None
    error_code: str | None


def _decode(row: AttemptRow) -> StageAttempt:
    return StageAttempt(
        row[0],
        row[1],
        ResearchStage(row[2]),
        cast(AttemptMode, row[3]),
        cast(AttemptStatus, row[4]),
        row[5],
        datetime.fromisoformat(row[6]),
        datetime.fromisoformat(row[7]) if row[7] is not None else None,
        row[8],
    )


def _attempt(connection: sqlite3.Connection, attempt_id: str) -> StageAttempt:
    row = cast(
        AttemptRow | None,
        connection.execute(
            f"SELECT {_COLUMNS} FROM research_stage_attempts WHERE attempt_id = ?", (attempt_id,)
        ).fetchone(),
    )
    if row is None:
        raise invalid_transition(attempt_id)
    return _decode(row)


def _owned(
    connection: sqlite3.Connection, attempt_id: str, expected_version: int
) -> tuple[StageAttempt, ResearchRun]:
    attempt = _attempt(connection, attempt_id)
    run = active_run(connection, attempt.run_id, expected_version)
    if attempt.status != "executing" or run.stage is not attempt.stage:
        raise invalid_transition(attempt.run_id)
    return attempt, run


def _finish(
    connection: sqlite3.Connection,
    attempt: StageAttempt,
    status: AttemptStatus,
    error_code: str | None = None,
) -> None:
    connection.execute(
        "UPDATE research_stage_attempts SET status = ?, finished_at = ?, error_code = ? "
        "WHERE attempt_id = ?",
        (status, utc_text(datetime.now(UTC)), error_code, attempt.attempt_id),
    )


class ExecutionStore:
    def __init__(self, store: ResearchStore) -> None:
        self.store = store
        self.db_path = store.db_path
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys=ON")
            for statement in SCHEMA_STATEMENTS:
                connection.execute(statement)

    def get_attempt(self, attempt_id: str) -> StageAttempt:
        with closing(sqlite3.connect(self.db_path)) as connection:
            return _attempt(connection, attempt_id)

    def latest_attempt(self, run_id: str, stage: ResearchStage) -> StageAttempt | None:
        with closing(sqlite3.connect(self.db_path)) as connection:
            row = cast(
                AttemptRow | None,
                connection.execute(
                    f"SELECT {_COLUMNS} FROM research_stage_attempts "
                    "WHERE run_id = ? AND stage = ? ORDER BY rowid DESC LIMIT 1",
                    (run_id, stage.value),
                ).fetchone(),
            )
            return _decode(row) if row is not None else None

    def begin(self, run: ResearchRun) -> StageAttempt:
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            current = active_run(connection, run.run_id, run.version)
            if current.stage not in NEXT_STAGE or current.state is not ResearchState.RUNNING:
                raise invalid_transition(run.run_id)
            row = cast(
                AttemptRow | None,
                connection.execute(
                    f"SELECT {_COLUMNS} FROM research_stage_attempts "
                    "WHERE run_id = ? ORDER BY rowid DESC LIMIT 1",
                    (run.run_id,),
                ).fetchone(),
            )
            previous = _decode(row) if row is not None else None
            resume = (
                previous is not None
                and previous.stage is run.stage
                and previous.status in ("executing", "failed", "superseded")
            )
            if previous is not None and previous.status == "executing":
                _finish(connection, previous, "superseded")
            attempt_id = str(uuid4())
            connection.execute(
                f"INSERT INTO research_stage_attempts ({_COLUMNS}) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    attempt_id,
                    run.run_id,
                    current.stage,
                    "resume" if resume else "execute",
                    "executing",
                    previous.attempt_id if resume and previous is not None else None,
                    utc_text(datetime.now(UTC)),
                    None,
                    None,
                ),
            )
            return _attempt(connection, attempt_id)

    def save_checkpoint(
        self, attempt_id: str, checkpoint: dict[str, JsonValue], expected_version: int
    ) -> ResearchRun:
        encoded = checkpoint_text(checkpoint)
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            _, run = _owned(connection, attempt_id, expected_version)
            return update_run(connection, run, run.state, run.stage, encoded)

    def complete(
        self,
        attempt_id: str,
        next_stage: ResearchStage,
        checkpoint: dict[str, JsonValue],
        expected_version: int,
    ) -> ResearchRun:
        encoded = checkpoint_text(checkpoint)
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            attempt, run = _owned(connection, attempt_id, expected_version)
            if NEXT_STAGE.get(run.stage) is not next_stage and not (
                run.stage is ResearchStage.REVIEW and next_stage is ResearchStage.EVIDENCE
            ):
                raise invalid_transition(run.run_id)
            state = (
                ResearchState.PUBLISHED
                if next_stage is ResearchStage.DONE
                else ResearchState.RUNNING
            )
            updated = update_run(connection, run, state, next_stage, encoded)
            _finish(connection, attempt, "completed")
            return updated

    def terminate(
        self, attempt_id: str, error: CoreError, expected_version: int, *, cancelled: bool = False
    ) -> ResearchRun:
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            attempt, run = _owned(connection, attempt_id, expected_version)
            state = ResearchState.CANCELLED if cancelled else ResearchState.FAILED
            stage = run.stage if cancelled else ResearchStage.FAILED
            updated = update_run(
                connection, run, state, stage, checkpoint_text(run.checkpoint), error.code
            )
            _finish(connection, attempt, "cancelled" if cancelled else "failed", error.code)
            return updated

    def close_terminal_attempt(self, attempt_id: str, expected_version: int) -> None:
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            attempt = _attempt(connection, attempt_id)
            run = load_run(connection, attempt.run_id)
            if (
                run is None
                or run.version != expected_version
                or run.state not in (ResearchState.CANCELLED, ResearchState.FAILED)
                or attempt.status != "executing"
                or run.last_active_stage is not attempt.stage
            ):
                raise invalid_transition(attempt.run_id)
            _finish(
                connection,
                attempt,
                "cancelled" if run.state is ResearchState.CANCELLED else "failed",
                run.error_code,
            )
