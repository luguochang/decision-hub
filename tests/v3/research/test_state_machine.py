"""真实 SQLite 验证研究流转、检查点与冻结输入的持久边界。"""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from typing import cast

import pytest
from alembic import command
from alembic.config import Config

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research import state_machine as research

AS_OF = datetime(2026, 10, 23, 10, tzinfo=UTC)


def create(store: research.ResearchStore) -> research.ResearchRun:
    return store.create_run("run-1", "BTC-USDT-PERP", "4h", AS_OF)


def advance_to_review(store: research.ResearchStore) -> research.ResearchRun:
    run = create(store)
    for stage in (
        research.ResearchStage.PREPARE,
        research.ResearchStage.EVIDENCE,
        research.ResearchStage.FORECAST,
        research.ResearchStage.PLAN,
        research.ResearchStage.REVIEW,
    ):
        run = store.transition(run.run_id, stage, {"source_id": "fixture:1"}, run.version)
    return run


def test_new_run_is_idle_and_full_chain_publishes_without_changing_inputs(tmp_path: Path) -> None:
    store = research.ResearchStore(tmp_path / "research.sqlite3")
    initial = create(store)
    assert initial.state is research.ResearchState.IDLE
    assert initial.stage is None and initial.last_active_stage is None
    assert initial.checkpoint == {} and initial.error_code is None and initial.version == 0
    run = advance_existing_to_done(store, initial)
    assert run.state is research.ResearchState.PUBLISHED
    assert run.stage is research.ResearchStage.DONE
    assert run.last_active_stage is research.ResearchStage.PUBLISH
    assert run.version == 7
    assert (run.run_id, run.symbol, run.horizon, run.as_of, run.created_at) == (
        "run-1",
        "BTC-USDT-PERP",
        "4h",
        AS_OF,
        initial.created_at,
    )
    assert run.updated_at >= initial.updated_at
    assert store.get_run("run-1") == run
    assert store.get_run("missing") is None


def advance_existing_to_done(
    store: research.ResearchStore, run: research.ResearchRun
) -> research.ResearchRun:
    for stage in (
        research.ResearchStage.PREPARE,
        research.ResearchStage.EVIDENCE,
        research.ResearchStage.FORECAST,
        research.ResearchStage.PLAN,
        research.ResearchStage.REVIEW,
        research.ResearchStage.PUBLISH,
        research.ResearchStage.DONE,
    ):
        run = store.transition(run.run_id, stage, {"source_id": "fixture:1"}, run.version)
        assert run.state is (
            research.ResearchState.PUBLISHED
            if stage is research.ResearchStage.DONE
            else research.ResearchState.RUNNING
        )
    return run


def test_review_can_explicitly_return_to_evidence_and_publish_same_run(tmp_path: Path) -> None:
    store = research.ResearchStore(tmp_path / "research.sqlite3")
    reviewed = advance_to_review(store)
    revised = store.transition(
        reviewed.run_id,
        research.ResearchStage.EVIDENCE,
        {"review_source_id": "review:1", "reason": "补证"},
        reviewed.version,
    )
    assert revised.version == 6
    assert revised.last_active_stage is research.ResearchStage.EVIDENCE
    for stage in (
        research.ResearchStage.FORECAST,
        research.ResearchStage.PLAN,
        research.ResearchStage.REVIEW,
        research.ResearchStage.PUBLISH,
        research.ResearchStage.DONE,
    ):
        revised = store.transition(revised.run_id, stage, revised.checkpoint, revised.version)
    assert revised.state is research.ResearchState.PUBLISHED
    assert revised.checkpoint == {"review_source_id": "review:1", "reason": "补证"}


@pytest.mark.parametrize("terminal", ["failed", "cancelled", "published"])
def test_terminal_runs_reject_all_later_mutations(tmp_path: Path, terminal: str) -> None:
    store = research.ResearchStore(tmp_path / "research.sqlite3")
    run = advance_to_review(store)
    failure = CoreError(ErrorCode.REVIEW_REJECTED, "审核拒绝。", source_id="review:1")
    if terminal == "failed":
        run = store.fail(run.run_id, failure, run.version)
        assert run.state is research.ResearchState.FAILED
        assert run.stage is research.ResearchStage.FAILED
        assert run.error_code is ErrorCode.REVIEW_REJECTED
    elif terminal == "cancelled":
        run = store.cancel(run.run_id, run.version)
        assert run.state is research.ResearchState.CANCELLED
        assert run.stage is research.ResearchStage.REVIEW
        assert run.error_code is ErrorCode.DSH_SESSION_CANCELLED
    else:
        run = store.transition(
            run.run_id, research.ResearchStage.PUBLISH, run.checkpoint, run.version
        )
        run = store.transition(run.run_id, research.ResearchStage.DONE, run.checkpoint, run.version)
    if terminal != "published":
        assert run.last_active_stage is research.ResearchStage.REVIEW
        assert run.checkpoint == {"source_id": "fixture:1"}
    for action in (
        lambda: store.transition(run.run_id, research.ResearchStage.EVIDENCE, {}, run.version),
        lambda: store.fail(run.run_id, failure, run.version),
        lambda: store.cancel(run.run_id, run.version),
    ):
        with pytest.raises(CoreError) as caught:
            action()
        assert caught.value.code is ErrorCode.STAGE_TRANSITION_INVALID
        assert store.get_run(run.run_id) == run


def test_skips_duplicates_and_stale_versions_do_not_overwrite_checkpoint(tmp_path: Path) -> None:
    store = research.ResearchStore(tmp_path / "research.sqlite3")
    run = create(store)
    for stage in (
        research.ResearchStage.EVIDENCE,
        research.ResearchStage.DONE,
        research.ResearchStage.FAILED,
    ):
        with pytest.raises(CoreError) as caught:
            store.transition(run.run_id, stage, {}, run.version)
        assert caught.value.code is ErrorCode.STAGE_TRANSITION_INVALID
    with pytest.raises(CoreError) as caught:
        create(store)
    assert caught.value.code is ErrorCode.STAGE_TRANSITION_INVALID
    saved = store.transition(run.run_id, research.ResearchStage.PREPARE, {"source_id": "s:1"}, 0)
    for action in (
        lambda: store.transition(run.run_id, research.ResearchStage.EVIDENCE, {}, 0),
        lambda: store.transition(run.run_id, research.ResearchStage.PREPARE, {}, saved.version),
        lambda: store.fail(run.run_id, CoreError(ErrorCode.DSH_SESSION_TIMEOUT, "超时。"), 0),
        lambda: store.cancel(run.run_id, 0),
    ):
        with pytest.raises(CoreError) as caught:
            action()
        assert caught.value.code is ErrorCode.STAGE_TRANSITION_INVALID
        assert store.get_run(run.run_id) == saved


def test_competing_workers_only_commit_one_version(tmp_path: Path) -> None:
    path = tmp_path / "research.sqlite3"
    create(research.ResearchStore(path))
    barrier = Barrier(2)

    def update(source: str) -> research.ResearchRun | ErrorCode:
        store = research.ResearchStore(path)
        barrier.wait(timeout=5)
        try:
            return store.transition(
                "run-1", research.ResearchStage.PREPARE, {"source_id": source}, 0
            )
        except CoreError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(update, ["s:1", "s:2"]))
    winners = [value for value in outcomes if isinstance(value, research.ResearchRun)]
    assert len(winners) == 1
    assert outcomes.count(ErrorCode.STAGE_TRANSITION_INVALID) == 1
    assert research.ResearchStore(path).get_run("run-1") == winners[0]
    assert winners[0].version == 1


def test_reopen_preserves_nested_checkpoint_and_failure_position(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "research.sqlite3"
    store = research.ResearchStore(path)
    run = create(store)
    checkpoint: dict[str, research.JsonValue] = {
        "sources": [{"source_id": "fixture:1", "known_at": "2026-10-23T09:59:00Z"}],
        "cursor": None,
        "complete": False,
        "count": 1,
    }
    run = store.transition(run.run_id, research.ResearchStage.PREPARE, checkpoint, run.version)
    checkpoint["count"] = 99
    assert run.checkpoint["count"] == 1
    failed = store.fail(run.run_id, CoreError(ErrorCode.EVIDENCE_INSUFFICIENT, "证据不足。"), 1)
    assert failed.last_active_stage is research.ResearchStage.PREPARE
    assert research.ResearchStore(path).get_run(run.run_id) == failed
    assert run.checkpoint["count"] == 1


@pytest.mark.parametrize("terminal", ["failed", "cancelled"])
def test_idle_run_can_end_without_inventing_a_completed_stage(
    tmp_path: Path, terminal: str
) -> None:
    store = research.ResearchStore(tmp_path / "research.sqlite3")
    run = create(store)
    if terminal == "failed":
        run = store.fail(run.run_id, CoreError(ErrorCode.DSH_SESSION_TIMEOUT, "超时。"), 0)
        assert run.stage is research.ResearchStage.FAILED
    else:
        run = store.cancel(run.run_id, 0)
        assert run.stage is None
    assert run.last_active_stage is None
    assert run.checkpoint == {} and run.version == 1


@pytest.mark.parametrize("field", ["run_id", "symbol", "horizon", "as_of", "created_at"])
def test_frozen_inputs_cannot_be_assigned_or_changed_by_sql(tmp_path: Path, field: str) -> None:
    path = tmp_path / "research.sqlite3"
    store = research.ResearchStore(path)
    run = create(store)
    with pytest.raises(FrozenInstanceError):
        setattr(run, field, "replacement")
    with closing(sqlite3.connect(path)) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="stage_transition_invalid"):
            connection.execute(f"UPDATE research_runs SET {field} = ?", ("replacement",))
        connection.rollback()
    assert store.get_run(run.run_id) == run


def test_offset_time_is_frozen_as_utc_and_naive_time_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "research.sqlite3"
    store = research.ResearchStore(path)
    offset = datetime(2026, 10, 23, 18, tzinfo=timezone(timedelta(hours=8)))
    run = store.create_run("run-1", "ETH-USDT-PERP", "72h", offset)
    assert run.as_of == AS_OF and run.as_of.tzinfo is UTC
    assert run.created_at.tzinfo is UTC and run.updated_at.tzinfo is UTC
    assert research.ResearchStore(path).get_run(run.run_id) == run
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT as_of FROM research_runs").fetchone() == (
            "2026-10-23T10:00:00.000000+00:00",
        )
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    with pytest.raises(ValueError, match="UTC|时区"):
        store.create_run("naive", "BTC-USDT-PERP", "24h", datetime(2026, 10, 23, 10))
    assert store.get_run("naive") is None


@pytest.mark.parametrize("symbol,horizon", [("BTC-USDT-SWAP", "4h"), ("ETH-USDT-PERP", "1h")])
def test_unsupported_inputs_do_not_create_a_run(tmp_path: Path, symbol: str, horizon: str) -> None:
    store = research.ResearchStore(tmp_path / "research.sqlite3")
    with pytest.raises(ValueError):
        store.create_run("unsupported", symbol, horizon, AS_OF)
    assert store.get_run("unsupported") is None


def test_nonfinite_checkpoint_rolls_back_and_missing_run_is_domain_error(tmp_path: Path) -> None:
    store = research.ResearchStore(tmp_path / "research.sqlite3")
    run = create(store)
    with pytest.raises(ValueError):
        store.transition(run.run_id, research.ResearchStage.PREPARE, {"bad": float("nan")}, 0)
    assert store.get_run(run.run_id) == run
    with pytest.raises(CoreError) as caught:
        store.cancel("missing", 0)
    assert caught.value.code is ErrorCode.STAGE_TRANSITION_INVALID


def test_nonobject_checkpoint_is_rejected_without_changing_run(tmp_path: Path) -> None:
    store = research.ResearchStore(tmp_path / "research.sqlite3")
    run = create(store)
    malformed = cast(dict[str, research.JsonValue], [])
    with pytest.raises(ValueError, match="JSON"):
        store.transition(run.run_id, research.ResearchStage.PREPARE, malformed, 0)
    assert store.get_run(run.run_id) == run


def test_alembic_upgrade_creates_compatible_research_table_in_temp_db(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[3]
    config = Config(str(root / "migrations_v3" / "alembic.ini"))
    path = tmp_path / "migrated.sqlite3"
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    command.upgrade(config, "v3_research_runs_003")
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "v3_research_runs_003",
        )
        assert connection.execute("SELECT count(*) FROM research_runs").fetchone() == (0,)
        connection.execute(
            "INSERT INTO research_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "migrated",
                "ETH-USDT-PERP",
                "24h",
                AS_OF.isoformat(),
                "idle",
                None,
                None,
                "{}",
                None,
                AS_OF.isoformat(),
                AS_OF.isoformat(),
                0,
            ),
        )
        connection.commit()
        for sql in (
            "UPDATE research_runs SET as_of = '2027-01-01T00:00:00+00:00'",
            "INSERT OR REPLACE INTO research_runs SELECT * FROM research_runs",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="stage_transition_invalid"):
                connection.execute(sql)
            connection.rollback()
    store = research.ResearchStore(path)
    run = create(store)
    assert store.transition(run.run_id, research.ResearchStage.PREPARE, {}, 0).version == 1
