"""字节内容寻址原件与独立来源观察，已归档内容只读。"""

import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import DEFAULT_DB_PATH

DEFAULT_ARTIFACT_DIRECTORY = DEFAULT_DB_PATH.parent / "artifacts"
_TABLE_KEYS = (("artifacts", "content_sha256"), ("artifact_observations", "observation_id"))
SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS artifacts (
        content_sha256 TEXT PRIMARY KEY NOT NULL
            CHECK (length(content_sha256) = 64 AND content_sha256 NOT GLOB '*[^0-9a-f]*'),
        byte_length INTEGER NOT NULL CHECK (byte_length >= 0),
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS artifact_observations (
        observation_id TEXT PRIMARY KEY NOT NULL
            CHECK (length(observation_id) = 64 AND observation_id NOT GLOB '*[^0-9a-f]*'),
        content_sha256 TEXT NOT NULL REFERENCES artifacts(content_sha256),
        source_id TEXT NOT NULL,
        source_uri TEXT NOT NULL,
        known_at TEXT NOT NULL,
        media_type TEXT NOT NULL
    )""",
    *(
        f"""CREATE TRIGGER IF NOT EXISTS {table}_reject_duplicate
        BEFORE INSERT ON {table}
        WHEN EXISTS (SELECT 1 FROM {table} WHERE {key} = NEW.{key})
        BEGIN SELECT RAISE(ABORT, 'feature_immutable_violation'); END"""
        for table, key in _TABLE_KEYS
    ),
    *(
        f"""CREATE TRIGGER IF NOT EXISTS {table}_reject_{operation.lower()}
        BEFORE {operation} ON {table}
        BEGIN SELECT RAISE(ABORT, 'feature_immutable_violation'); END"""
        for table, _ in _TABLE_KEYS
        for operation in ("UPDATE", "DELETE")
    ),
)
type ObservationRow = tuple[str, str, str, str, str, str]
_OBSERVATION_COLUMNS = "observation_id, content_sha256, source_id, source_uri, known_at, media_type"


@dataclass(frozen=True)
class ArtifactObservation:
    observation_id: str
    content_sha256: str
    source_id: str
    source_uri: str
    known_at: datetime
    media_type: str


def _utc_text(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("原件观察时点必须携带时区，使用 UTC 存储。")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _identity(digest: str, source_id: str, source_uri: str, known_at: str, media_type: str) -> str:
    metadata = {
        "content_sha256": digest,
        "source_id": source_id,
        "source_uri": source_uri,
        "known_at": known_at,
        "media_type": media_type,
    }
    canonical = json.dumps(metadata, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _mismatch(digest: str) -> CoreError:
    return CoreError(
        ErrorCode.REPLAY_MISMATCH,
        "原件内容或观察元数据校验不一致。",
        content_sha256=digest,
        reason="artifact_tampered",
    )


def _missing(digest: str) -> CoreError:
    return CoreError(
        ErrorCode.FEATURE_NOT_FOUND,
        "未找到原件。",
        content_sha256=digest,
        reason="artifact_not_found",
    )


def _observation(connection: sqlite3.Connection, observation_id: str) -> ArtifactObservation | None:
    row = cast(
        ObservationRow | None,
        connection.execute(
            f"SELECT {_OBSERVATION_COLUMNS} FROM artifact_observations WHERE observation_id = ?",
            (observation_id,),
        ).fetchone(),
    )
    if row is None:
        return None
    try:
        known_at = datetime.fromisoformat(row[4])
        canonical_time = _utc_text(known_at)
    except ValueError:
        raise _mismatch(row[1]) from None
    if row[0] != _identity(row[1], row[2], row[3], canonical_time, row[5]):
        raise _mismatch(row[1])
    return ArtifactObservation(row[0], row[1], row[2], row[3], known_at.astimezone(UTC), row[5])


class ArtifactStore:
    """元数据原子提交；文件先写入，事务失败时保留未引用原件。"""

    def __init__(
        self, db_path: Path = DEFAULT_DB_PATH, directory: Path = DEFAULT_ARTIFACT_DIRECTORY
    ) -> None:
        self.db_path = db_path.resolve()
        self.directory = directory.resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.directory.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA foreign_keys=ON")
            for statement in SCHEMA_STATEMENTS:
                connection.execute(statement)

    def _path(self, digest: str) -> Path:
        if re.fullmatch("[0-9a-f]{64}", digest) is None:
            raise ValueError("原件 SHA256 必须为 64 位小写十六进制。")
        path = self.directory / digest
        if path.is_symlink() or path.is_dir():
            raise _mismatch(digest)
        return path

    def _read_content(self, digest: str, byte_length: int) -> bytes:
        try:
            content = self._path(digest).read_bytes()
        except FileNotFoundError:
            raise _missing(digest) from None
        except IsADirectoryError:
            raise _mismatch(digest) from None
        if len(content) != byte_length or hashlib.sha256(content).hexdigest() != digest:
            raise _mismatch(digest)
        return content

    def _write_original(self, content: bytes, digest: str) -> None:
        try:
            with self._path(digest).open("xb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            pass
        self._read_content(digest, len(content))

    def put(
        self,
        content: bytes,
        *,
        source_id: str,
        source_uri: str,
        known_at: datetime,
        media_type: str,
    ) -> ArtifactObservation:
        if not isinstance(cast("object", content), bytes):
            raise TypeError("原件必须是 bytes。")
        if any(not value.strip() for value in (source_id, source_uri, media_type)):
            raise ValueError("原件来源、来源地址与媒体类型不能为空。")
        known_at_text = _utc_text(known_at)
        digest = hashlib.sha256(content).hexdigest()
        identity = _identity(digest, source_id, source_uri, known_at_text, media_type)
        try:
            with closing(sqlite3.connect(self.db_path)) as connection, connection:
                connection.execute("PRAGMA foreign_keys=ON")
                connection.execute("BEGIN IMMEDIATE")
                self._write_original(content, digest)
                self._register_content(connection, digest, len(content))
                existing = _observation(connection, identity)
                if existing is not None:
                    return existing
                connection.execute(
                    f"INSERT INTO artifact_observations ({_OBSERVATION_COLUMNS}) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (identity, digest, source_id, source_uri, known_at_text, media_type),
                )
                return ArtifactObservation(
                    identity, digest, source_id, source_uri, known_at.astimezone(UTC), media_type
                )
        except sqlite3.IntegrityError as error:
            if str(error) != ErrorCode.FEATURE_IMMUTABLE_VIOLATION.value:
                raise
            raise CoreError(
                ErrorCode.FEATURE_IMMUTABLE_VIOLATION,
                "已归档原件和来源观察不可改写。",
                content_sha256=digest,
            ) from error

    def _register_content(
        self, connection: sqlite3.Connection, digest: str, byte_length: int
    ) -> None:
        row = cast(
            tuple[int] | None,
            connection.execute(
                "SELECT byte_length FROM artifacts WHERE content_sha256 = ?",
                (digest,),
            ).fetchone(),
        )
        if row is None:
            connection.execute(
                "INSERT INTO artifacts VALUES (?, ?, ?)",
                (digest, byte_length, _utc_text(datetime.now(UTC))),
            )
        elif row[0] != byte_length:
            raise _mismatch(digest)

    def read(self, content_sha256: str) -> bytes:
        self._path(content_sha256)
        with closing(sqlite3.connect(self.db_path)) as connection:
            row = cast(
                tuple[int] | None,
                connection.execute(
                    "SELECT byte_length FROM artifacts WHERE content_sha256 = ?",
                    (content_sha256,),
                ).fetchone(),
            )
        if row is None:
            raise _missing(content_sha256)
        return self._read_content(content_sha256, row[0])

    def get_observation(self, observation_id: str) -> ArtifactObservation | None:
        with closing(sqlite3.connect(self.db_path)) as connection:
            return _observation(connection, observation_id)

    def find_observation(
        self,
        *,
        content_sha256: str,
        source_id: str,
        source_uri: str,
        known_at: datetime,
        media_type: str,
    ) -> ArtifactObservation | None:
        if re.fullmatch("[0-9a-f]{64}", content_sha256) is None:
            raise ValueError("原件 SHA256 必须为 64 位小写十六进制。")
        identity = _identity(content_sha256, source_id, source_uri, _utc_text(known_at), media_type)
        return self.get_observation(identity)
