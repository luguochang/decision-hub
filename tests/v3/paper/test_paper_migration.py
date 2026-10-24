"""迁移只在临时库运行，并逐表保持原有行不变。"""

import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config


def test_migration_keeps_prior_rows_and_installs_the_three_paper_tables(tmp_path: Path) -> None:
    path = tmp_path / "migration.sqlite3"
    config = Config("migrations_v3/alembic.ini")
    config.set_main_option("sqlalchemy.url", "sqlite:///" + path.as_posix())
    command.upgrade(config, "v3_horizon_requests_009")
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO research_requests VALUES (?,?,?,?,?,?,?,?)",
            (
                "synthetic-request",
                "BTC-USDT-PERP",
                "72h",
                "queued",
                "2026-01-01T00:00:00+00:00",
                "2026-01-01T00:00:00+00:00",
                None,
                None,
            ),
        )
        tables = [
            str(row[0])
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name!='alembic_version'"
            )
        ]
        before = {
            table: db.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
            for table in tables
        }
    command.upgrade(config, "v3_paper_accounts_013")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "v3_paper_accounts_013",
        )
        for table, rows in before.items():
            assert db.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall() == rows
        installed = {
            str(row[0]) for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"paper_accounts", "paper_ledger", "paper_positions"} <= installed
        assert (
            len(
                db.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'paper_%'"
                ).fetchall()
            )
            >= 9
        )
