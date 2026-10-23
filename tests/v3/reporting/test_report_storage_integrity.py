"""不可变SQL和文件原件、绑定不符与浅冻结非法JSON均不能成为报告。"""

import hashlib
import sqlite3
from contextlib import closing
from copy import deepcopy
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.reporting.snapshot_models import ResearchSnapshot, canonical_bytes
from packages.core_v3.reporting.storage import ReportStore

from .test_report_storage_support import ReportFixture
from .test_report_storage_support import candidate as candidate
from .test_report_storage_support import plan_harness as plan_harness
from .test_report_storage_support import review_harness as review_harness


def changed_snapshot(snapshot: ResearchSnapshot, changes: dict[str, object]) -> ResearchSnapshot:
    run = snapshot.body.run.model_copy(update=changes)
    body = snapshot.body.model_copy(update={"run": run})
    return ResearchSnapshot(
        schema_version=1,
        body=body,
        body_sha256=hashlib.sha256(canonical_bytes(body.model_dump(mode="json"))).hexdigest(),
    )


@pytest.mark.parametrize(
    "operation", ["update", "delete", "replace", "duplicate", "replace_run_alias"]
)
async def test_sql_candidate_cannot_update_delete_or_replace_existing_record(
    candidate: ReportFixture, operation: str
) -> None:
    value = candidate
    value.store.put(value.identity, value.snapshot)
    with closing(sqlite3.connect(value.store.db_path)) as db:
        before = db.execute("SELECT * FROM reports").fetchall()
        sql = {
            "update": "UPDATE reports SET byte_length=byte_length+1",
            "delete": "DELETE FROM reports",
            "replace": "INSERT OR REPLACE INTO reports SELECT * FROM reports",
            "duplicate": "INSERT INTO reports SELECT * FROM reports",
            "replace_run_alias": """INSERT OR REPLACE INTO reports
                SELECT 'report-alias',run_id,?,identity_json,created_at,
                    snapshot_sha256,file_sha256,byte_length FROM reports""",
        }[operation]
        with pytest.raises(sqlite3.IntegrityError, match="feature_immutable_violation"):
            db.execute(sql, ("a" * 64,) if operation == "replace_run_alias" else ())
        assert db.execute("SELECT * FROM reports").fetchall() == before


@pytest.mark.parametrize("damage", ["plan", "review", "input", "owner", "capture"])
async def test_mismatched_business_capture_cannot_create_candidate(
    candidate: ReportFixture, damage: str
) -> None:
    value = candidate
    checkpoint = deepcopy(value.snapshot.body.run.checkpoint)
    identity = value.identity
    if damage == "capture":
        from packages.core_v3.research.state_machine import ResearchStage, ResearchState

        snapshot = changed_snapshot(
            value.snapshot, {"state": ResearchState.PUBLISHED, "stage": ResearchStage.DONE}
        )
    else:
        if damage in ("plan", "review"):
            checkpoint[damage] = {"synthetic": "forged"}
        else:
            identity = identity.model_copy(
                update={
                    "review_input_sha256" if damage == "input" else "review_attempt_id": "a" * 64
                }
            )
        snapshot = changed_snapshot(value.snapshot, {"checkpoint": checkpoint})
    with pytest.raises(CoreError) as caught:
        value.store.put(identity, snapshot)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH
    assert value.store.candidate_for_run(value.run.run_id) is None
    assert list(value.store.directory.iterdir()) == []


@pytest.mark.parametrize("node", ["bad_bytes", "directory"])
async def test_existing_hash_named_bad_original_is_never_overwritten(
    candidate: ReportFixture, node: str
) -> None:
    path = candidate.store.directory / (candidate.snapshot.body_sha256 + ".json")
    if node == "directory":
        path.mkdir()
    else:
        path.write_bytes(b"corrupt original")
    with pytest.raises(CoreError) as caught:
        candidate.store.put(candidate.identity, candidate.snapshot)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH
    assert path.is_dir() if node == "directory" else path.read_bytes() == b"corrupt original"
    assert candidate.store.candidate_for_run(candidate.run.run_id) is None


async def test_published_read_keeps_missing_and_tampered_file_errors(
    candidate: ReportFixture,
) -> None:
    value = candidate
    value.store.put(value.identity, value.snapshot)
    value.publish()
    path = value.store.directory / (value.snapshot.body_sha256 + ".json")
    path.write_bytes(b"wrong")
    with pytest.raises(CoreError) as caught:
        value.store.get_published(value.identity.report_id)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH
    path.unlink()
    with pytest.raises(CoreError) as missing:
        value.store.get_published(value.identity.report_id)
    assert missing.value.code is ErrorCode.FEATURE_NOT_FOUND


async def test_shallow_frozen_nan_is_not_serialized_to_null_and_accepted(
    candidate: ReportFixture,
) -> None:
    checkpoint = {**candidate.snapshot.body.run.checkpoint, "unused_extension": None}
    valid = changed_snapshot(candidate.snapshot, {"checkpoint": checkpoint})
    corrupted = valid.model_copy(
        update={
            "body": valid.body.model_copy(
                update={
                    "run": valid.body.run.model_copy(
                        update={"checkpoint": {**checkpoint, "unused_extension": float("nan")}}
                    ),
                }
            )
        }
    )
    with pytest.raises(CoreError):
        candidate.store.put(candidate.identity, corrupted)
    assert candidate.store.candidate_for_run(candidate.run.run_id) is None


async def test_report_migration_independently_creates_immutable_schema(
    candidate: ReportFixture, tmp_path: Path
) -> None:
    root = Path(__file__).resolve().parents[3]
    path = tmp_path / "migration.sqlite3"
    config = Config(str(root / "migrations_v3/alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    command.upgrade(config, "v3_reports_008")
    candidate.store.put(candidate.identity, candidate.snapshot)
    with closing(sqlite3.connect(candidate.store.db_path)) as source:
        run = source.execute(
            "SELECT * FROM research_runs WHERE run_id=?", (candidate.run.run_id,)
        ).fetchone()
        row = source.execute("SELECT * FROM reports").fetchone()
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "v3_reports_008",
        )
        names = {
            item[0] for item in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
        }
        assert {
            "reports_reject_duplicate",
            "reports_reject_update",
            "reports_reject_delete",
        } <= names
        db.execute("INSERT INTO research_runs VALUES (" + ",".join("?" for _ in run) + ")", run)
        db.execute("INSERT INTO reports VALUES (" + ",".join("?" for _ in row) + ")", row)
        for sql in (
            "UPDATE reports SET byte_length=1",
            "DELETE FROM reports",
            "INSERT OR REPLACE INTO reports SELECT * FROM reports",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="feature_immutable_violation"):
                db.execute(sql)
        assert db.execute("SELECT * FROM reports").fetchone() == row


def test_injected_database_default_report_directory_stays_with_database(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "isolated.sqlite3")
    assert store.directory == (tmp_path / "reports").resolve()
    assert store.get_published("missing") is None


async def test_changed_bytes_after_file_write_cannot_be_committed_as_valid_candidate(
    candidate: ReportFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from packages.core_v3.reporting import storage

    original = storage.write_snapshot

    def changed(snapshot: ResearchSnapshot, path: Path) -> None:
        original(snapshot, path)
        path.write_bytes(b"synthetic partial file corruption")

    monkeypatch.setattr(storage, "write_snapshot", changed)
    with pytest.raises(CoreError) as caught:
        candidate.store.put(candidate.identity, candidate.snapshot)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH
    assert candidate.store.candidate_for_run(candidate.run.run_id) is None
