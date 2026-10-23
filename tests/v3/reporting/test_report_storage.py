"""报告candidate在文件和SQL落盘后仍隐藏，真实terminal后才可读。"""

import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.reporting import storage
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.state_machine import JsonValue

from .test_report_storage_support import ReportFixture, later
from .test_report_storage_support import candidate as candidate
from .test_report_storage_support import plan_harness as plan_harness
from .test_report_storage_support import review_harness as review_harness


def row_count(store: ReportStore) -> int:
    with closing(sqlite3.connect(store.db_path)) as db:
        return db.execute("SELECT count(*) FROM reports").fetchone()[0]


async def test_create_only_candidate_is_hidden_until_real_terminal_and_reopens(
    candidate: ReportFixture,
) -> None:
    value = candidate
    saved = value.store.put(value.identity, value.snapshot)
    path = value.store.directory / (saved.record.snapshot_sha256 + ".json")
    raw = path.read_bytes()
    assert (
        saved.snapshot == value.snapshot
        and saved.record.created_at == value.snapshot.body.generated_at
    )
    assert (
        saved.record.identity == value.identity
        and saved.record.report_id == value.identity.report_id
    )
    assert saved.record.file_sha256 == hashlib.sha256(
        raw
    ).hexdigest() and saved.record.byte_length == len(raw)
    assert value.store.candidate_for_run(value.run.run_id) == saved
    assert value.store.get_published(value.identity.report_id) is None
    value.publish()
    reopened = ReportStore(value.store.db_path, value.store.directory)
    assert reopened.get_published(value.identity.report_id) == saved
    assert (
        reopened.candidate_for_run("missing") is None
        and reopened.get_published("../../missing") is None
    )
    assert len(saved.snapshot.body.session_logs) == 5


async def test_same_identity_reuses_original_snapshot_clock_file_and_record(
    candidate: ReportFixture,
) -> None:
    value = candidate
    first = value.store.put(value.identity, value.snapshot)
    again = value.store.put(value.identity, later(value.snapshot))
    assert again == first and again.snapshot.body.generated_at == value.snapshot.body.generated_at
    assert row_count(value.store) == 1 and len(list(value.store.directory.iterdir())) == 1


async def test_existing_run_report_cannot_be_replaced_with_new_business_identity(
    candidate: ReportFixture,
) -> None:
    value = candidate
    first = value.store.put(value.identity, value.snapshot)
    changed = value.identity.model_copy(update={"review_sha256": "a" * 64})
    with pytest.raises(CoreError) as caught:
        value.store.put(changed, value.snapshot)
    assert caught.value.code is ErrorCode.FEATURE_IMMUTABLE_VIOLATION
    assert value.store.candidate_for_run(value.run.run_id) == first and row_count(value.store) == 1


@pytest.mark.parametrize("damage", ["state", "stage", "missing_id", "wrong_id"])
async def test_candidate_or_wrong_terminal_never_leaks_as_published(
    candidate: ReportFixture, damage: str
) -> None:
    value = candidate
    value.store.put(value.identity, value.snapshot)
    done = value.publish()
    checkpoint: dict[str, JsonValue] = dict(done.checkpoint)
    state, stage = "published", "done"
    if damage == "state":
        state = "running"
    elif damage == "stage":
        stage = "publish"
    elif damage == "missing_id":
        del checkpoint["report_id"]
    else:
        checkpoint["report_id"] = "report-other"
    from packages.core_v3.research.state_machine import checkpoint_text

    with closing(sqlite3.connect(value.store.db_path)) as db, db:
        db.execute(
            "UPDATE research_runs SET state=?,stage=?,checkpoint_json=? WHERE run_id=?",
            (state, stage, checkpoint_text(checkpoint), value.run.run_id),
        )
    assert value.store.get_published(value.identity.report_id) is None


@pytest.mark.parametrize("damage", ["bytes", "length", "identity", "missing"])
async def test_read_revalidates_file_and_metadata_without_replacing_bad_original(
    candidate: ReportFixture, damage: str
) -> None:
    value = candidate
    saved = value.store.put(value.identity, value.snapshot)
    path = value.store.directory / (saved.record.snapshot_sha256 + ".json")
    if damage == "bytes":
        path.write_bytes(b"corrupt")
    elif damage == "missing":
        path.unlink()
    else:
        with closing(sqlite3.connect(value.store.db_path)) as db, db:
            db.execute("DROP TRIGGER reports_reject_update")
            if damage == "length":
                db.execute("UPDATE reports SET byte_length=byte_length+1")
            else:
                db.execute("UPDATE reports SET business_sha256=?", ("a" * 64,))
    with pytest.raises(CoreError) as caught:
        value.store.candidate_for_run(value.run.run_id)
    assert caught.value.code is (
        ErrorCode.FEATURE_NOT_FOUND if damage == "missing" else ErrorCode.REPLAY_MISMATCH
    )
    if damage == "bytes":
        assert path.read_bytes() == b"corrupt"
    assert row_count(value.store) == 1


async def test_file_write_failure_cannot_create_sql_candidate(
    candidate: ReportFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    def disk_failure(*args: object, **kwargs: object) -> None:
        raise OSError("合成磁盘失败")

    monkeypatch.setattr(storage, "write_snapshot", disk_failure)
    with pytest.raises(OSError):
        candidate.store.put(candidate.identity, candidate.snapshot)
    assert (
        row_count(candidate.store) == 0
        and candidate.store.get_published(candidate.identity.report_id) is None
    )


async def test_sql_failure_leaves_hidden_original_and_retry_reuses_the_same_file(
    candidate: ReportFixture,
) -> None:
    value = candidate
    with closing(sqlite3.connect(value.store.db_path)) as db, db:
        db.execute("""CREATE TRIGGER synthetic_report_failure BEFORE INSERT ON reports
            BEGIN SELECT RAISE(ABORT, 'feature_immutable_violation'); END""")
    with pytest.raises(CoreError):
        value.store.put(value.identity, value.snapshot)
    originals = list(value.store.directory.iterdir())
    assert row_count(value.store) == 0 and len(originals) == 1
    assert value.store.get_published(value.identity.report_id) is None
    with closing(sqlite3.connect(value.store.db_path)) as db, db:
        db.execute("DROP TRIGGER synthetic_report_failure")
    value.store.put(value.identity, value.snapshot)
    assert row_count(value.store) == 1 and list(value.store.directory.iterdir()) == originals


async def test_concurrent_put_has_one_identity_one_clock_and_one_file(
    candidate: ReportFixture,
) -> None:
    value, barrier = candidate, Barrier(2)

    def put(offset: int) -> object:
        barrier.wait(timeout=5)
        return value.store.put(
            value.identity, value.snapshot if offset == 0 else later(value.snapshot)
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(put, (0, 1)))
    assert results[0] == results[1] and row_count(value.store) == 1
    assert len(list(value.store.directory.iterdir())) == 1
