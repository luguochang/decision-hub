"""私有日历迁移独立目标可升级，且不破坏旧任务的表。"""

import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config


def test_private_events_revision_creates_append_only_tables(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[3]
    config = Config(str(root / "migrations_v3" / "alembic.ini"))
    path = tmp_path / "events.db"
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    command.upgrade(config, "v3_events_011")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "v3_events_011",
        )
        tables = {
            str(row[0]) for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {
            "features",
            "events",
            "event_observations",
            "calendar_fetches",
            "event_trigger_intents",
            "event_trigger_states",
            "research_requests",
        } <= tables
        triggers = {
            str(row[0]) for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
        }
        for table in (
            "events",
            "event_observations",
            "calendar_fetches",
            "event_trigger_intents",
            "event_trigger_states",
        ):
            assert f"{table}_no_update" in triggers
            assert f"{table}_no_delete" in triggers
            assert f"{table}_no_duplicate" in triggers
