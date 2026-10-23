"""用真实临时 SQLite 验证事前信息集和不可变写入边界。"""

import sqlite3
from contextlib import closing
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store import query
from packages.core_v3.feature_store.storage import DEFAULT_DB_PATH, Feature, FeatureStore

AS_OF = datetime(2026, 10, 23, 10, 0, tzinfo=UTC)


def feature(*, minute: int = 0, source: str = "okx:one") -> Feature:
    return Feature(
        "kline_1m",
        "BTC-USDT-PERP",
        AS_OF + timedelta(minutes=minute),
        {"close": "67000.125", "confirmed": True},
        source,
    )


def test_as_of_includes_exact_boundary_and_sorts_without_future_rows(tmp_path: Path) -> None:
    with FeatureStore(tmp_path / "features.sqlite3") as store:
        assert store.write_features([feature(minute=1), feature(), feature(minute=-1)]) == 3
        actual = store.get_features_as_of("BTC-USDT-PERP", AS_OF, ["kline_1m"])
    assert [item.known_at.isoformat() for item in actual] == [
        "2026-10-23T09:59:00+00:00",
        "2026-10-23T10:00:00+00:00",
    ]
    assert actual[1].data == {"close": "67000.125", "confirmed": True}
    assert actual[1].source_id == "okx:one"


def test_asset_and_type_filters_exclude_unrequested_information(tmp_path: Path) -> None:
    with FeatureStore(tmp_path / "features.sqlite3") as store:
        store.write_features(
            [
                feature(),
                replace(feature(), symbol="ETH-USDT-PERP"),
                replace(feature(), feature_type="funding_rate"),
            ]
        )
        assert store.get_features_as_of("BTC-USDT-PERP", AS_OF, ["kline_1m"]) == [feature()]
        assert store.get_features_as_of("BTC-USDT-PERP", AS_OF, []) == []
        assert store.get_features_as_of("unknown", AS_OF, ["kline_1m"]) == []


@pytest.mark.parametrize("changed", [False, True])
def test_duplicate_keys_raise_domain_error_even_for_identical_data(
    tmp_path: Path, changed: bool
) -> None:
    original = feature()
    duplicate = replace(original, data={"close": "1"}) if changed else original
    with FeatureStore(tmp_path / "features.sqlite3") as store:
        store.write_features([original])
        with pytest.raises(CoreError) as caught:
            store.write_features([duplicate])
        assert caught.value.code is ErrorCode.FEATURE_IMMUTABLE_VIOLATION
        actual = store.get_features_as_of(original.symbol, AS_OF, [original.feature_type])
        assert actual == [original]


def test_timezone_offsets_use_the_same_utc_key_and_fixed_precision(tmp_path: Path) -> None:
    path = tmp_path / "features.sqlite3"
    offset_time = datetime(2026, 10, 23, 18, tzinfo=timezone(timedelta(hours=8)))
    offset = replace(feature(), known_at=offset_time)
    with FeatureStore(path) as store:
        store.write_features([offset])
        assert store.get_features_as_of(offset.symbol, AS_OF, [offset.feature_type]) == [feature()]
        with pytest.raises(CoreError):
            store.write_features([feature()])
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT known_at FROM features").fetchone() == (
            "2026-10-23T10:00:00.000000+00:00",
        )


def test_failed_batch_rolls_back_all_new_rows_and_keeps_store_usable(tmp_path: Path) -> None:
    with FeatureStore(tmp_path / "features.sqlite3") as store:
        store.write_features([feature()])
        with pytest.raises(CoreError):
            store.write_features([feature(minute=-2), feature()])
        assert store.get_features_as_of(feature().symbol, AS_OF, ["kline_1m"]) == [feature()]
        assert store.write_features([feature(minute=-1)]) == 1


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE features SET data_json = '{}'",
        "DELETE FROM features",
        "INSERT OR REPLACE INTO features "
        "SELECT feature_type, symbol, known_at, '{}', source_id FROM features",
    ],
)
def test_direct_sql_cannot_modify_or_replace_frozen_rows(tmp_path: Path, sql: str) -> None:
    path = tmp_path / "features.sqlite3"
    with FeatureStore(path) as store:
        store.write_features([feature()])
        with closing(sqlite3.connect(path)) as connection:
            with pytest.raises(sqlite3.IntegrityError, match="feature_immutable_violation"):
                connection.execute(sql)
            connection.rollback()
        assert store.get_features_as_of(feature().symbol, AS_OF, ["kline_1m"]) == [feature()]


def test_reopen_preserves_features_and_unrelated_existing_data(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "features.sqlite3"
    with FeatureStore(path) as store:
        store.write_features([feature()])
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE unrelated (value TEXT)")
        connection.execute("INSERT INTO unrelated VALUES ('preserve')")
        connection.commit()
    with FeatureStore(path) as reopened:
        assert reopened.get_features_as_of(feature().symbol, AS_OF, ["kline_1m"]) == [feature()]
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT value FROM unrelated").fetchone() == ("preserve",)
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)


def test_feature_identity_cannot_be_mutated_after_creation() -> None:
    value = feature()
    attribute = "source_id"
    with pytest.raises(FrozenInstanceError):
        setattr(value, attribute, "replacement")


def test_naive_timestamps_are_rejected_without_partial_batch_write(tmp_path: Path) -> None:
    naive = datetime(2026, 10, 23, 10)
    with FeatureStore(tmp_path / "features.sqlite3") as store:
        with pytest.raises(ValueError, match="UTC|时区|timezone"):
            store.write_features([feature(), replace(feature(minute=-1), known_at=naive)])
        assert store.get_features_as_of(feature().symbol, AS_OF, ["kline_1m"]) == []
        with pytest.raises(ValueError, match="UTC|时区|timezone"):
            store.get_features_as_of(feature().symbol, naive, [])


def test_default_query_reads_real_isolated_database_independent_of_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path(__file__).resolve().parents[3]
    assert DEFAULT_DB_PATH == root / "data" / "v3" / "decision_hub_v3.sqlite3"
    path = tmp_path / "features.sqlite3"
    with FeatureStore(path) as store:
        store.write_features([feature()])
    monkeypatch.setattr(query, "DEFAULT_DB_PATH", path)
    monkeypatch.chdir(tmp_path)
    assert query.get_features_as_of(feature().symbol, AS_OF, ["kline_1m"]) == [feature()]


def test_alembic_creates_v3_feature_table_and_sql_immutability(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[3]
    config = Config(str(root / "migrations_v3" / "alembic.ini"))
    path = tmp_path / "migrated.sqlite3"
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    command.upgrade(config, "head")
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "INSERT INTO features VALUES (?, ?, ?, ?, ?)",
            ("kline_1m", "BTC-USDT-PERP", "2026-10-23T10:00:00.000000+00:00", "{}", "okx:1"),
        )
        connection.commit()
        with pytest.raises(sqlite3.IntegrityError, match="feature_immutable_violation"):
            connection.execute("UPDATE features SET data_json = '{\"close\": 1}'")
        connection.rollback()
        assert connection.execute("SELECT data_json FROM features").fetchall() == [("{}",)]
