"""在写入边界冻结外部特征，为实时与回放提供相同的时点信息集。"""

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, cast

from packages.core_v3.errors import CoreError, ErrorCode

DEFAULT_DB_PATH = Path(__file__).resolve().parents[3] / "data" / "v3" / "decision_hub_v3.sqlite3"

SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS features (
        feature_type TEXT NOT NULL,
        symbol TEXT NOT NULL,
        known_at TEXT NOT NULL,
        data_json TEXT NOT NULL,
        source_id TEXT NOT NULL,
        PRIMARY KEY (feature_type, symbol, known_at, source_id)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_features_symbol_known_at_type "
    "ON features (symbol, known_at, feature_type)",
    """CREATE TRIGGER IF NOT EXISTS features_reject_duplicate
    BEFORE INSERT ON features
    WHEN EXISTS (
        SELECT 1 FROM features WHERE feature_type = NEW.feature_type
        AND symbol = NEW.symbol AND known_at = NEW.known_at AND source_id = NEW.source_id
    ) BEGIN
        SELECT RAISE(ABORT, 'feature_immutable_violation');
    END""",
    """CREATE TRIGGER IF NOT EXISTS features_reject_update
    BEFORE UPDATE ON features BEGIN
        SELECT RAISE(ABORT, 'feature_immutable_violation');
    END""",
    """CREATE TRIGGER IF NOT EXISTS features_reject_delete
    BEFORE DELETE ON features BEGIN
        SELECT RAISE(ABORT, 'feature_immutable_violation');
    END""",
)


@dataclass(frozen=True)
class Feature:
    feature_type: str
    symbol: str
    known_at: datetime
    data: dict[str, Any]
    source_id: str


def _utc_text(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("特征时点必须携带时区，使用 UTC 存储。")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _encode(feature: Feature) -> tuple[str, str, str, str, str]:
    return (
        feature.feature_type,
        feature.symbol,
        _utc_text(feature.known_at),
        json.dumps(
            feature.data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ),
        feature.source_id,
    )


def _decode(row: tuple[str, str, str, str, str]) -> Feature:
    return Feature(
        feature_type=row[0],
        symbol=row[1],
        known_at=datetime.fromisoformat(row[2]),
        data=cast(dict[str, Any], json.loads(row[3])),
        source_id=row[4],
    )


class FeatureStore:
    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = db_path.resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(self.db_path)
        try:
            self._connection.execute("PRAGMA journal_mode=WAL")
            with self._connection:
                for statement in SCHEMA_STATEMENTS:
                    self._connection.execute(statement)
        except BaseException:
            self._connection.close()
            raise

    def write_features(self, features: Sequence[Feature]) -> int:
        rows = [_encode(feature) for feature in features]
        try:
            with self._connection:
                self._connection.executemany(
                    "INSERT INTO features (feature_type, symbol, known_at, data_json, source_id) "
                    "VALUES (?, ?, ?, ?, ?)",
                    rows,
                )
        except sqlite3.IntegrityError as error:
            if str(error) != ErrorCode.FEATURE_IMMUTABLE_VIOLATION.value:
                raise
            raise CoreError(
                ErrorCode.FEATURE_IMMUTABLE_VIOLATION,
                "已有特征已冻结，不允许重复写入或覆盖。",
                batch_size=len(rows),
            ) from error
        return len(rows)

    def get_features_as_of(
        self, symbol: str, as_of: datetime, feature_types: list[str]
    ) -> list[Feature]:
        upper_bound = _utc_text(as_of)
        if not feature_types:
            return []
        placeholders = ", ".join("?" for _ in feature_types)
        rows = cast(
            list[tuple[str, str, str, str, str]],
            self._connection.execute(
                "SELECT feature_type, symbol, known_at, data_json, source_id FROM features "
                f"WHERE symbol = ? AND known_at <= ? AND feature_type IN ({placeholders}) "
                "ORDER BY known_at, feature_type, source_id",
                (symbol, upper_bound, *feature_types),
            ).fetchall(),
        )
        return [_decode(row) for row in rows]

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> "FeatureStore":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
