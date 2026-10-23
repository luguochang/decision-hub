"""合成原件以真实临时文件与 SQLite 验证不可变、去重与来源观察。"""

import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier

import pytest
from alembic import command
from alembic.config import Config

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.artifacts import ArtifactStore

KNOWN_AT = datetime(2026, 1, 1, 12, tzinfo=UTC)
CONTENT = b'{"synthetic":true,"price":"123.4500"}'


def make_store(tmp_path: Path) -> ArtifactStore:
    return ArtifactStore(tmp_path / "archive.sqlite3", tmp_path / "originals")


def put_sample(store: ArtifactStore) -> str:
    return store.put(
        CONTENT,
        source_id="synthetic:1",
        source_uri="synthetic://source/1",
        known_at=KNOWN_AT,
        media_type="application/json",
    ).observation_id


def counts(store: ArtifactStore) -> tuple[int, int]:
    with closing(sqlite3.connect(store.db_path)) as connection:
        artifacts: int = connection.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0]
        observations: int = connection.execute(
            "SELECT COUNT(*) FROM artifact_observations"
        ).fetchone()[0]
    return artifacts, observations


def test_content_hash_original_and_provenance_survive_reopening(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    observation_id = put_sample(store)
    digest = hashlib.sha256(CONTENT).hexdigest()
    reopened = make_store(tmp_path)
    observation = reopened.get_observation(observation_id)
    assert observation is not None
    assert observation.content_sha256 == digest
    assert observation.source_id == "synthetic:1"
    assert observation.source_uri == "synthetic://source/1"
    assert observation.media_type == "application/json"
    assert observation.known_at == KNOWN_AT
    assert reopened.read(digest) == CONTENT
    assert (store.directory / digest).read_bytes() == CONTENT
    with closing(sqlite3.connect(store.db_path)) as connection:
        row = connection.execute(
            "SELECT content_sha256, byte_length, created_at FROM artifacts"
        ).fetchone()
        assert row[0:2] == (digest, len(CONTENT))
        assert datetime.fromisoformat(row[2]).utcoffset() == timedelta(0)


def test_identical_observation_is_idempotent_and_does_not_rewrite_original(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    first_id = put_sample(store)
    original = next(store.directory.iterdir())
    initial_stat = original.stat()
    assert put_sample(store) == first_id
    assert counts(store) == (1, 1)
    assert original.stat().st_mtime_ns == initial_stat.st_mtime_ns


@pytest.mark.parametrize("field", ["source_id", "source_uri", "known_at", "media_type"])
def test_same_bytes_deduplicate_while_distinct_observation_metadata_remains(
    tmp_path: Path, field: str
) -> None:
    store = make_store(tmp_path)
    first_id = put_sample(store)
    second = store.put(
        CONTENT,
        source_id="synthetic:2" if field == "source_id" else "synthetic:1",
        source_uri="synthetic://source/2" if field == "source_uri" else "synthetic://source/1",
        known_at=KNOWN_AT + timedelta(seconds=1) if field == "known_at" else KNOWN_AT,
        media_type="text/plain" if field == "media_type" else "application/json",
    )
    assert second.observation_id != first_id
    assert counts(store) == (1, 2)
    assert len(list(store.directory.iterdir())) == 1
    assert store.get_observation(first_id) is not None
    assert store.get_observation(second.observation_id) == second


def test_timezone_equivalent_known_at_uses_same_canonical_observation_id(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    first_id = put_sample(store)
    observation = store.put(
        CONTENT,
        source_id="synthetic:1",
        source_uri="synthetic://source/1",
        known_at=KNOWN_AT.astimezone(timezone(timedelta(hours=8))),
        media_type="application/json",
    )
    assert observation.observation_id == first_id
    assert observation.known_at.tzinfo is UTC
    assert counts(store) == (1, 1)


def test_naive_known_at_is_rejected_before_original_or_metadata_write(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    with pytest.raises(ValueError):
        store.put(
            CONTENT,
            source_id="synthetic:1",
            source_uri="synthetic://source/1",
            known_at=datetime(2026, 1, 1),
            media_type="application/json",
        )
    assert counts(store) == (0, 0)
    assert list(store.directory.iterdir()) == []


@pytest.mark.parametrize("content", [b"", b"\x00\xff\x00"])
def test_arbitrary_binary_and_empty_bytes_are_exact(tmp_path: Path, content: bytes) -> None:
    store = make_store(tmp_path)
    observation = store.put(
        content,
        source_id="synthetic:binary",
        source_uri="synthetic://binary",
        known_at=KNOWN_AT,
        media_type="application/octet-stream",
    )
    assert store.read(observation.content_sha256) == content


@pytest.mark.parametrize("bad_bytes", [b"x" * len(CONTENT), b"shorter"])
def test_tampered_original_is_explicit_mismatch_even_during_idempotent_put(
    tmp_path: Path, bad_bytes: bytes
) -> None:
    store = make_store(tmp_path)
    put_sample(store)
    original = next(store.directory.iterdir())
    original.write_bytes(bad_bytes)
    for operation in (lambda: store.read(original.name), lambda: put_sample(store)):
        with pytest.raises(CoreError) as caught:
            operation()
        assert caught.value.code is ErrorCode.REPLAY_MISMATCH
    assert original.read_bytes() == bad_bytes
    assert counts(store) == (1, 1)


def test_preexisting_wrong_hash_named_bytes_are_never_overwritten(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    original = store.directory / hashlib.sha256(CONTENT).hexdigest()
    original.write_bytes(b"synthetic damaged original")
    with pytest.raises(CoreError) as caught:
        put_sample(store)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH
    assert original.read_bytes() == b"synthetic damaged original"
    assert counts(store) == (0, 0)


def test_missing_metadata_or_original_is_feature_not_found(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    assert store.get_observation("missing") is None
    with pytest.raises(CoreError) as caught:
        store.read("0" * 64)
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND
    assert caught.value.context["reason"] == "artifact_not_found"
    put_sample(store)
    original = next(store.directory.iterdir())
    digest = original.name
    original.unlink()
    with pytest.raises(CoreError) as caught:
        store.read(digest)
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND


@pytest.mark.parametrize("digest", ["../escape", "a" * 63, "A" * 64, "g" * 64, "/" * 64])
def test_read_only_accepts_canonical_sha256_not_paths(tmp_path: Path, digest: str) -> None:
    with pytest.raises(ValueError):
        make_store(tmp_path).read(digest)


@pytest.mark.parametrize("table", ["artifacts", "artifact_observations"])
@pytest.mark.parametrize("operation", ["update", "delete", "replace", "duplicate"])
def test_sql_freezes_both_tables_including_insert_or_replace(
    tmp_path: Path, table: str, operation: str
) -> None:
    store = make_store(tmp_path)
    put_sample(store)
    with closing(sqlite3.connect(store.db_path)) as connection:
        before = connection.execute(f"SELECT * FROM {table}").fetchall()
        field = "created_at" if table == "artifacts" else "source_id"
        statements = {
            "update": f"UPDATE {table} SET {field} = 'changed'",
            "delete": f"DELETE FROM {table}",
            "replace": f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}",
            "duplicate": f"INSERT INTO {table} SELECT * FROM {table}",
        }
        with pytest.raises(sqlite3.IntegrityError, match="feature_immutable_violation"):
            connection.execute(statements[operation])
        assert connection.execute(f"SELECT * FROM {table}").fetchall() == before


def test_metadata_transaction_rolls_back_without_deleting_orphan_original(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    with closing(sqlite3.connect(store.db_path)) as connection, connection:
        connection.execute("""CREATE TRIGGER synthetic_observation_failure
            BEFORE INSERT ON artifact_observations
            BEGIN SELECT RAISE(ABORT, 'feature_immutable_violation'); END""")
    with pytest.raises(CoreError) as caught:
        put_sample(store)
    assert caught.value.code is ErrorCode.FEATURE_IMMUTABLE_VIOLATION
    assert counts(store) == (0, 0)
    originals = list(store.directory.iterdir())
    assert len(originals) == 1 and originals[0].read_bytes() == CONTENT
    with closing(sqlite3.connect(store.db_path)) as connection, connection:
        connection.execute("DROP TRIGGER synthetic_observation_failure")
    put_sample(store)
    assert counts(store) == (1, 1)
    assert list(store.directory.iterdir()) == originals


def test_migration_creates_frozen_schema_at_explicit_artifact_revision(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[3]
    db_path = tmp_path / "migrated.sqlite3"
    config = Config(str(root / "migrations_v3/alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{db_path.as_posix()}")
    command.upgrade(config, "v3_artifacts_005")
    with closing(sqlite3.connect(db_path)) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "v3_artifacts_005",
        )
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"artifacts", "artifact_observations"} <= tables
        triggers = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
        }
        assert {
            f"{table}_reject_{operation}"
            for table in ("artifacts", "artifact_observations")
            for operation in ("duplicate", "update", "delete")
        } <= triggers
    store = ArtifactStore(db_path, tmp_path / "originals")
    put_sample(store)
    assert counts(store) == (1, 1)


def test_concurrent_sources_share_one_complete_original(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    barrier = Barrier(2)

    def write(source_id: str) -> str:
        barrier.wait(timeout=5)
        return store.put(
            CONTENT,
            source_id=source_id,
            source_uri="synthetic://parallel",
            known_at=KNOWN_AT,
            media_type="application/json",
        ).observation_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        identities = list(pool.map(write, ("synthetic:left", "synthetic:right")))
    assert identities[0] != identities[1]
    assert counts(store) == (1, 2)
    assert len(list(store.directory.iterdir())) == 1
    assert store.read(hashlib.sha256(CONTENT).hexdigest()) == CONTENT


def test_read_verifies_metadata_length_as_well_as_the_content_hash(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    put_sample(store)
    with closing(sqlite3.connect(store.db_path)) as connection, connection:
        connection.execute("DROP TRIGGER artifacts_reject_update")
        connection.execute("UPDATE artifacts SET byte_length = byte_length + 1")
    with pytest.raises(CoreError) as caught:
        store.read(hashlib.sha256(CONTENT).hexdigest())
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH


def test_hash_named_directory_is_invalid_original_and_is_never_replaced(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    wrong_node = store.directory / hashlib.sha256(CONTENT).hexdigest()
    wrong_node.mkdir()
    with pytest.raises(CoreError) as caught:
        put_sample(store)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH
    assert wrong_node.is_dir()
    assert counts(store) == (0, 0)
