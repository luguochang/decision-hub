"""私有014只添订单事实；旧账户与账本原行保留。"""

import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config

from packages.core_v3.paper.account import PaperAccountStore

from .test_account import CREATED


def test_order_migration_preserves_genesis_and_installs_append_guards(tmp_path: Path) -> None:
    path = tmp_path / "migration.sqlite3"
    config = Config("migrations_v3/alembic.ini")
    config.set_main_option("sqlalchemy.url", "sqlite:///" + path.as_posix())
    command.upgrade(config, "v3_paper_accounts_013")
    store = PaperAccountStore(path, clock=lambda: CREATED)
    store.create_account("paper", command_id="synthetic:create")
    with sqlite3.connect(path) as db:
        before = {
            table: db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            for table in ("paper_accounts", "paper_ledger", "paper_positions")
        }
    command.upgrade(config, "head")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "v3_paper_orders_014",
        )
        assert {
            row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        } >= {"paper_orders", "paper_order_events", "paper_execution_fills", "paper_lots"}
        for table, rows in before.items():
            assert db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() == rows
