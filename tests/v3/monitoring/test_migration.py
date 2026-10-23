import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config


def test_private_migration_preserves_requests_and_enforces_immutable_rows(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[3]
    db_path = tmp_path / "migration.sqlite3"
    config = Config(str(root / "migrations_v3/alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations_v3"))
    config.set_main_option("sqlalchemy.url", "sqlite:///" + db_path.as_posix())
    command.upgrade(config, "v3_horizon_requests_009")
    request_id = str(uuid4())
    with sqlite3.connect(db_path) as db:
        db.execute(
            "INSERT INTO research_requests VALUES (?,?,?,?,?,?,?,?)",
            (
                request_id,
                "BTC-USDT-PERP",
                "72h",
                "queued",
                "2026-01-01Z",
                "2026-01-01Z",
                None,
                None,
            ),
        )
    command.upgrade(config, "v3_monitors_012")
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT request_id,horizon FROM research_requests").fetchall() == [
            (request_id, "72h")
        ]
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {
            "monitors",
            "monitor_revisions",
            "condition_logs",
            "monitor_triggers",
            "monitor_outbox",
            "monitor_outbox_events",
        } <= tables
        monitor_id = str(uuid4())
        db.execute(
            "INSERT INTO monitors VALUES (?,?,?,?,?,?,?)",
            (monitor_id, "BTC-USDT-PERP", "4h", 1, 1, "active", "2026-01-01Z"),
        )
        db.execute(
            "INSERT INTO monitor_revisions VALUES (?,?,?,?,?,?)",
            (monitor_id, 1, str(uuid4()), "synthetic", "{}", "synthetic"),
        )
        for sql in (
            "UPDATE monitor_revisions SET body_json='tamper'",
            "DELETE FROM monitor_revisions",
            "INSERT OR REPLACE INTO monitor_revisions SELECT * FROM monitor_revisions",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(sql)
        assert (
            db.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "v3_monitors_012"
        )
