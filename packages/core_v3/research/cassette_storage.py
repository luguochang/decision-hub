"""把一次 HTTP 交互冻结为内容寻址 JSON，SQLite 仅保存可检索的元数据。"""

import hashlib
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from packages.core_v3.errors import CoreError, ErrorCode

SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS cassettes (
        cassette_id TEXT NOT NULL,
        sequence INTEGER NOT NULL CHECK (sequence >= 0),
        request_fingerprint TEXT NOT NULL CHECK (length(request_fingerprint) = 64),
        content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (cassette_id, sequence)
    )""",
    """CREATE TRIGGER IF NOT EXISTS cassettes_reject_duplicate
    BEFORE INSERT ON cassettes
    WHEN EXISTS (
        SELECT 1 FROM cassettes WHERE cassette_id = NEW.cassette_id AND sequence = NEW.sequence
    ) BEGIN
        SELECT RAISE(ABORT, 'replay_mismatch');
    END""",
    """CREATE TRIGGER IF NOT EXISTS cassettes_reject_update
    BEFORE UPDATE ON cassettes BEGIN
        SELECT RAISE(ABORT, 'replay_mismatch');
    END""",
    """CREATE TRIGGER IF NOT EXISTS cassettes_reject_delete
    BEFORE DELETE ON cassettes BEGIN
        SELECT RAISE(ABORT, 'replay_mismatch');
    END""",
)


class RequestData(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    method: str
    url: str
    headers: tuple[tuple[str, str], ...]
    body_b64: str

    def fingerprint(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode("utf-8")).hexdigest()


class ResponseData(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    status: int = Field(ge=100, le=599)
    headers: tuple[tuple[str, str], ...]
    body_b64: str


class TransportFailure(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    type: str
    message: str


class Exchange(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    schema_version: Literal[1] = 1
    cassette_id: str
    sequence: int = Field(ge=0)
    recorded_at: str
    request: RequestData
    response: ResponseData | None = None
    error: TransportFailure | None = None


def mismatch(cassette_id: str, sequence: int) -> CoreError:
    return CoreError(
        ErrorCode.REPLAY_MISMATCH,
        "回放请求、顺序或原件校验不一致。",
        cassette_id=cassette_id,
        sequence=sequence,
    )


class CassetteStore:
    """每次操作独立连接；可重开，也不要求客户端拥有数据库连接生命周期。"""

    def __init__(self, db_path: Path, directory: Path) -> None:
        self.db_path = db_path.resolve()
        self.directory = directory.resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.directory.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path)) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            with connection:
                for statement in SCHEMA_STATEMENTS:
                    connection.execute(statement)

    def append(
        self,
        cassette_id: str,
        request: RequestData,
        *,
        response: ResponseData | None = None,
        error: TransportFailure | None = None,
    ) -> int:
        if (response is None) == (error is None):
            raise ValueError("一次录制必须包含响应或传输异常。")
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row: tuple[int] = connection.execute(
                "SELECT COALESCE(MAX(sequence) + 1, 0) FROM cassettes WHERE cassette_id = ?",
                (cassette_id,),
            ).fetchone()
            exchange = Exchange(
                cassette_id=cassette_id,
                sequence=row[0],
                recorded_at=datetime.now(UTC).isoformat(timespec="microseconds"),
                request=request,
                response=response,
                error=error,
            )
            digest = self._write_original(exchange)
            connection.execute(
                "INSERT INTO cassettes VALUES (?, ?, ?, ?, ?)",
                (cassette_id, row[0], request.fingerprint(), digest, exchange.recorded_at),
            )
        return row[0]

    def load(self, cassette_id: str, sequence: int) -> Exchange:
        with closing(sqlite3.connect(self.db_path)) as connection:
            row: tuple[str, str, str] | None = connection.execute(
                "SELECT request_fingerprint, content_sha256, recorded_at FROM cassettes "
                "WHERE cassette_id = ? AND sequence = ?",
                (cassette_id, sequence),
            ).fetchone()
            if row is None:
                exists = connection.execute(
                    "SELECT 1 FROM cassettes WHERE cassette_id = ? LIMIT 1", (cassette_id,)
                ).fetchone()
                if exists is None:
                    raise CoreError(
                        ErrorCode.CASSETTE_NOT_FOUND, "未找到录制。", cassette_id=cassette_id
                    )
                raise mismatch(cassette_id, sequence)
        return self._read_original(cassette_id, sequence, row)

    def _write_original(self, exchange: Exchange) -> str:
        content = exchange.model_dump_json().encode("utf-8")
        digest = hashlib.sha256(content).hexdigest()
        path = self.directory / f"{digest}.json"
        try:
            with path.open("xb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            if path.read_bytes() != content:
                raise mismatch(exchange.cassette_id, exchange.sequence) from None
        return digest

    def _read_original(
        self, cassette_id: str, sequence: int, row: tuple[str, str, str]
    ) -> Exchange:
        fingerprint, digest, recorded_at = row
        if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
            raise mismatch(cassette_id, sequence)
        try:
            content = (self.directory / f"{digest}.json").read_bytes()
            if hashlib.sha256(content).hexdigest() != digest:
                raise mismatch(cassette_id, sequence)
            exchange = Exchange.model_validate_json(content)
        except (OSError, ValidationError) as error:
            raise mismatch(cassette_id, sequence) from error
        if (
            exchange.cassette_id != cassette_id
            or exchange.sequence != sequence
            or exchange.recorded_at != recorded_at
            or exchange.request.fingerprint() != fingerprint
            or (exchange.response is None) == (exchange.error is None)
        ):
            raise mismatch(cassette_id, sequence)
        return exchange
