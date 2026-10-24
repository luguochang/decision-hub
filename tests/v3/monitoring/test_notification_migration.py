import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config


def test_notification_private_migration_is_append_only_and_preserves_monitor_tables(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[3]
    database = tmp_path / "migration.sqlite3"
    config = Config(str(root / "migrations_v3/alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations_v3"))
    config.set_main_option("sqlalchemy.url", "sqlite:///" + database.as_posix())
    command.upgrade(config, "v3_notifications_015")
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "v3_notifications_015",
        )
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {
            "notification_intents",
            "notification_facts",
            "condition_logs",
            "monitor_outbox",
        } <= tables
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("INSERT INTO notification_intents VALUES ('n','action','{}','hash')")
        db.execute("INSERT INTO notification_facts VALUES ('n',0,'prepared','{}','hash')")
        for table in ("notification_intents", "notification_facts"):
            for query in (
                f"UPDATE {table} SET body_json='changed'",
                f"DELETE FROM {table}",
                f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}",
            ):
                with pytest.raises(sqlite3.IntegrityError, match="feature_immutable_violation"):
                    db.execute(query)
