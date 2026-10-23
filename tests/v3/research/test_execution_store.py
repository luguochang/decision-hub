"""真实 SQLite 验证阶段执行归属、检查点与完成流转的事务边界。"""

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.state_machine import ResearchStage, ResearchState, ResearchStore


def prepare(store: ResearchStore, as_of: datetime) -> None:
    store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    store.transition("r1", ResearchStage.PREPARE, {}, 0)


def test_owned_checkpoint_is_authoritative_and_stale_context_is_rejected(
    research_store: ResearchStore, as_of: datetime
) -> None:
    prepare(research_store, as_of)
    executions = ExecutionStore(research_store)
    run = research_store.get_run("r1")
    assert run is not None
    attempt = executions.begin(run)
    assert attempt.mode == "execute" and attempt.status == "executing"
    saved = executions.save_checkpoint(
        attempt.attempt_id, {"request_id": "synthetic:1"}, run.version
    )
    assert saved.stage is ResearchStage.PREPARE and saved.version == run.version + 1
    assert research_store.get_run("r1") == saved
    with pytest.raises(CoreError):
        executions.save_checkpoint(attempt.attempt_id, {}, run.version)
    resumed = executions.begin(saved)
    assert resumed.mode == "resume" and resumed.previous_attempt_id == attempt.attempt_id
    with pytest.raises(CoreError):
        executions.save_checkpoint(attempt.attempt_id, {}, saved.version)
    assert executions.get_attempt(attempt.attempt_id).status == "superseded"
    assert research_store.get_run("r1") == saved


def test_completion_and_stage_transition_commit_together(
    research_store: ResearchStore, db_path: Path, as_of: datetime
) -> None:
    prepare(research_store, as_of)
    executions = ExecutionStore(research_store)
    run = research_store.get_run("r1")
    assert run is not None
    attempt = executions.begin(run)
    with pytest.raises(CoreError):
        executions.complete(attempt.attempt_id, ResearchStage.PLAN, {}, run.version)
    assert executions.get_attempt(attempt.attempt_id).status == "executing"
    assert research_store.get_run("r1") == run
    advanced = executions.complete(
        attempt.attempt_id, ResearchStage.EVIDENCE, {"ready": True}, run.version
    )
    assert advanced.stage is ResearchStage.EVIDENCE
    assert executions.get_attempt(attempt.attempt_id).status == "completed"
    with closing(sqlite3.connect(db_path)) as connection:
        assert connection.execute("SELECT checkpoint_json FROM research_runs").fetchone() == (
            '{"ready":true}',
        )
        assert connection.execute("SELECT status FROM research_stage_attempts").fetchone() == (
            "completed",
        )
    with pytest.raises(CoreError):
        executions.save_checkpoint(attempt.attempt_id, {}, advanced.version)


def test_failure_and_explicit_resume_preserve_checkpoint(
    research_store: ResearchStore, as_of: datetime
) -> None:
    prepare(research_store, as_of)
    executions = ExecutionStore(research_store)
    run = research_store.get_run("r1")
    assert run is not None
    attempt = executions.begin(run)
    saved = executions.save_checkpoint(attempt.attempt_id, {"intent": "synthetic"}, run.version)
    error = CoreError(ErrorCode.EVIDENCE_INSUFFICIENT, "合成证据不足。")
    failed = executions.terminate(attempt.attempt_id, error, saved.version)
    assert failed.state is ResearchState.FAILED
    assert failed.checkpoint == saved.checkpoint
    resumed = research_store.resume_failed("r1", failed.version)
    assert resumed.stage is ResearchStage.PREPARE and resumed.error_code is None
    assert resumed.checkpoint == saved.checkpoint
    assert executions.begin(resumed).mode == "resume"
    with pytest.raises(CoreError):
        research_store.resume_failed("r1", resumed.version)


def test_direct_checkpoint_requires_running_current_version(
    research_store: ResearchStore, as_of: datetime
) -> None:
    research_store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    with pytest.raises(CoreError):
        research_store.save_checkpoint("r1", {}, 0)
    run = research_store.transition("r1", ResearchStage.PREPARE, {}, 0)
    saved = research_store.save_checkpoint("r1", {"position": 1}, run.version)
    assert saved.stage is run.stage and saved.checkpoint == {"position": 1}
    with pytest.raises(CoreError):
        research_store.save_checkpoint("r1", {}, run.version)
    cancelled = research_store.cancel("r1", saved.version)
    with pytest.raises(CoreError):
        research_store.save_checkpoint("r1", {}, cancelled.version)


def test_migration_creates_attempt_schema_and_retains_attempt_identity(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[3]
    config = Config(str(root / "migrations_v3/alembic.ini"))
    db_path = tmp_path / "migrated.sqlite3"
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{db_path.as_posix()}")
    command.upgrade(config, "v3_stage_attempts_004")
    with closing(sqlite3.connect(db_path)) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "v3_stage_attempts_004",
        )
        assert connection.execute("SELECT count(*) FROM research_stage_attempts").fetchone() == (0,)
    store = ResearchStore(db_path)
    prepare(store, datetime.fromisoformat("2026-01-01T12:00:00+00:00"))
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute(
            "INSERT INTO research_stage_attempts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "migrated-attempt",
                "r1",
                "prepare",
                "execute",
                "completed",
                None,
                "2026-01-01T12:00:00+00:00",
                "2026-01-01T12:00:00+00:00",
                None,
            ),
        )
    assert_attempt_replacement_rejected(db_path, "migrated-attempt")


def test_attempt_finish_sql_failure_rolls_back_stage_and_checkpoint(
    research_store: ResearchStore, db_path: Path, as_of: datetime
) -> None:
    prepare(research_store, as_of)
    executions = ExecutionStore(research_store)
    run = research_store.get_run("r1")
    assert run is not None
    attempt = executions.begin(run)
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("""CREATE TRIGGER synthetic_finish_failure
            BEFORE UPDATE ON research_stage_attempts
            WHEN NEW.status = 'completed'
            BEGIN SELECT RAISE(ABORT, 'synthetic_disk_failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="synthetic_disk_failure"):
        executions.complete(attempt.attempt_id, ResearchStage.EVIDENCE, {"bad": True}, run.version)
    assert research_store.get_run("r1") == run
    assert executions.get_attempt(attempt.attempt_id).status == "executing"


def assert_attempt_replacement_rejected(db_path: Path, attempt_id: str) -> None:
    with closing(sqlite3.connect(db_path)) as connection:
        previous = connection.execute(
            "SELECT * FROM research_stage_attempts WHERE attempt_id = ?", (attempt_id,)
        ).fetchone()
        with pytest.raises(sqlite3.IntegrityError, match="stage_transition_invalid"):
            connection.execute(
                "INSERT OR REPLACE INTO research_stage_attempts "
                "SELECT attempt_id, run_id, 'evidence', mode, status, previous_attempt_id, "
                "started_at, finished_at, error_code FROM research_stage_attempts "
                "WHERE attempt_id = ?",
                (attempt_id,),
            )
        connection.rollback()
        assert (
            connection.execute(
                "SELECT * FROM research_stage_attempts WHERE attempt_id = ?", (attempt_id,)
            ).fetchone()
            == previous
        )


def test_completed_attempt_cannot_be_replaced_with_rewritten_stage(
    research_store: ResearchStore, db_path: Path, as_of: datetime
) -> None:
    prepare(research_store, as_of)
    executions = ExecutionStore(research_store)
    run = research_store.get_run("r1")
    assert run is not None
    attempt = executions.begin(run)
    executions.complete(attempt.attempt_id, ResearchStage.EVIDENCE, {}, run.version)
    previous = executions.get_attempt(attempt.attempt_id)
    assert_attempt_replacement_rejected(db_path, attempt.attempt_id)
    assert executions.get_attempt(attempt.attempt_id) == previous
