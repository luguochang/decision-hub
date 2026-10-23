"""短事务与写入指纹校验，不跨外部等待持锁。"""

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.monitoring.models import MonitorModel, canonical, digest


def invalid(reason: str) -> CoreError:
    return CoreError(ErrorCode.STAGE_TRANSITION_INVALID, "监控状态或操作不一致。", reason=reason)


def mismatch(reason: str) -> CoreError:
    return CoreError(ErrorCode.REPLAY_MISMATCH, "监控事实或原件指纹不一致。", reason=reason)


@contextmanager
def connection(path: Path, *, write: bool = False) -> Generator[sqlite3.Connection]:
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        with db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
    except sqlite3.IntegrityError as error:
        code = (
            ErrorCode.STAGE_TRANSITION_INVALID
            if str(error) == "stage_transition_invalid"
            else ErrorCode.FEATURE_IMMUTABLE_VIOLATION
        )
        raise CoreError(code, "监控事实不能覆盖、删除或违反引用约束。") from error
    finally:
        db.close()


def encoded(value: MonitorModel) -> tuple[str, str]:
    data = value.model_dump(mode="json")
    return canonical(data), digest(data)


def decoded[T: MonitorModel](model: type[T], row: sqlite3.Row) -> T:
    try:
        value = model.model_validate_json(row["body_json"])
        body, fingerprint = encoded(value)
        if row["body_sha256"] != fingerprint or row["body_json"] != body:
            raise mismatch("monitor_record_tampered")
        values = value.model_dump(mode="json")
        for key in (
            "monitor_id",
            "revision",
            "sequence",
            "command_id",
            "command_sha256",
            "action_id",
            "trigger_id",
            "state",
            "owner",
            "tick_at",
        ):
            if key in row.keys() and key in values and row[key] != values[key]:
                raise mismatch("monitor_row_identity_mismatch")
        return value
    except (ValidationError, ValueError, TypeError) as error:
        raise mismatch("monitor_record_invalid") from error
