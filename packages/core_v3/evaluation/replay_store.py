"""严格只读的原件读取与cassette适配，不运行源库的初始化器。"""

import hashlib
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import NoReturn, cast

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.evaluation.replay_models import OriginalRef, Status, relative_path
from packages.core_v3.research.cassette_storage import (
    CassetteStore,
    Exchange,
    RequestData,
    ResponseData,
    TransportFailure,
)
from packages.core_v3.research.state_machine import JsonValue


def problem(reason: str, status: Status = "mismatched") -> NoReturn:
    raise CoreError(
        ErrorCode.REPLAY_MISMATCH, "回放原件或登记契约不一致。", reason=reason, status=status
    )


def resolve(root: Path, relative: str) -> Path:
    relative_path(relative)
    resolved = (root.resolve() / relative).resolve()
    if not resolved.is_relative_to(root.resolve()):
        problem("source_path_escape", "corrupt")
    return resolved


def file_ref(root: Path, path: Path) -> OriginalRef:
    body = path.read_bytes()
    return OriginalRef(
        path=path.resolve().relative_to(root.resolve()).as_posix(),
        sha256=hashlib.sha256(body).hexdigest(),
        byte_length=len(body),
    )


def read_original(root: Path, ref: OriginalRef) -> bytes:
    try:
        body = resolve(root, ref.path).read_bytes()
    except FileNotFoundError:
        problem("original_missing", "unavailable")
    except OSError:
        problem("original_unreadable", "unavailable")
    if len(body) != ref.byte_length or hashlib.sha256(body).hexdigest() != ref.sha256:
        problem("original_hash_mismatch", "corrupt")
    return body


def _pairs(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    value: dict[str, JsonValue] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("重复JSON键。")
        value[key] = item
    return value


def _constant(_: str) -> NoReturn:
    raise ValueError("非有限JSON数值。")


def _finite(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("非有限JSON数值。")
    return result


def read_value(root: Path, ref: OriginalRef) -> JsonValue:
    try:
        value = cast(
            JsonValue,
            json.loads(
                read_original(root, ref),
                object_pairs_hook=_pairs,
                parse_constant=_constant,
                parse_float=_finite,
            ),
        )
    except (ValueError, UnicodeError, RecursionError):
        problem("original_json_invalid", "corrupt")
    return value


def read_json(root: Path, ref: OriginalRef) -> dict[str, JsonValue]:
    value = read_value(root, ref)
    if not isinstance(value, dict):
        problem("original_not_object", "corrupt")
    return value


class ReadOnlyCassetteStore(CassetteStore):
    def __init__(self, db_path: Path, directory: Path) -> None:
        self.db_path = db_path.resolve()
        self.directory = directory.resolve()
        if not self.db_path.is_file() or not self.directory.is_dir():
            problem("cassette_source_missing", "unavailable")
        if any(
            Path(str(self.db_path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")
        ):
            problem("cassette_requires_sealed_standalone_database", "unavailable")

    def append(
        self,
        cassette_id: str,
        request: RequestData,
        *,
        response: ResponseData | None = None,
        error: TransportFailure | None = None,
    ) -> int:
        raise PermissionError("回放禁止写入源cassette。")

    def _write_original(self, exchange: Exchange) -> str:
        raise PermissionError("回放禁止写入原件。")

    def rows(self, cassette_id: str) -> tuple[tuple[int, str], ...]:
        with closing(
            sqlite3.connect(self.db_path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=3)
        ) as db:
            db.execute("PRAGMA query_only=ON")
            return tuple(
                cast(
                    list[tuple[int, str]],
                    db.execute(
                        "SELECT sequence,content_sha256 FROM cassettes "
                        "WHERE cassette_id=? ORDER BY sequence",
                        (cassette_id,),
                    ).fetchall(),
                )
            )

    def load(self, cassette_id: str, sequence: int) -> Exchange:
        with closing(
            sqlite3.connect(self.db_path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=3)
        ) as db:
            db.execute("PRAGMA query_only=ON")
            row = cast(
                tuple[str, str, str] | None,
                db.execute(
                    "SELECT request_fingerprint,content_sha256,recorded_at FROM cassettes "
                    "WHERE cassette_id=? AND sequence=?",
                    (cassette_id, sequence),
                ).fetchone(),
            )
        if row is None:
            problem("cassette_exchange_missing", "unavailable")
        return self._read_original(cassette_id, sequence, row)
