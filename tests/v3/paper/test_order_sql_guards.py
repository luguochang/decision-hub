"""SQLite自身拒绝覆盖和跨资金归属，应用读取仍核完整原件链。"""

import sqlite3

import pytest

from packages.core_v3.paper import lots, order_storage
from packages.core_v3.paper.order_models import ConfirmPaperOrder

from .test_order_fills import next_bar, services
from .test_order_support import OrderEnvironment


def test_order_event_cannot_reference_a_nonexistent_account_ledger_sequence(
    order_environment: OrderEnvironment,
) -> None:
    env = order_environment
    service, _ = services(env)
    order = service.confirm(ConfirmPaperOrder.model_validate(env.command()))
    state = order.event.state.model_copy(update={"version": 2})
    with sqlite3.connect(env.accounts.db_path) as db:
        with pytest.raises(sqlite3.IntegrityError):
            order_storage.append_event(
                db,
                frozen=order.frozen,
                state=state,
                operation_id="synthetic:bad-ledger",
                kind="observed",
                ledger_sequence=999,
                recorded_at=env.clock,
                reason="synthetic",
            )


def test_lot_identity_cannot_move_to_a_different_position_on_a_later_version(
    order_environment: OrderEnvironment,
) -> None:
    env = order_environment
    service, executor = services(env)
    order = service.confirm(ConfirmPaperOrder.model_validate(env.command()))
    original, opened = next_bar(env, "110")
    result = executor.apply(
        executor.observe(
            order.order_id, account_id="paper", bar_observation_id=original, open_at=opened
        )
    )
    with sqlite3.connect(env.accounts.db_path) as db:
        lot = lots.read_lots(db, "paper", result.order.frozen.position_id)[0]
        bad = lot.model_copy(update={"position_id": "foreign-position", "version": 2})
        with pytest.raises(sqlite3.IntegrityError):
            lots.append_lot(db, bad)


def test_every_order_fact_rejects_replace_update_delete_and_retains_original_rows(
    order_environment: OrderEnvironment,
) -> None:
    env = order_environment
    service, executor = services(env)
    order = service.confirm(ConfirmPaperOrder.model_validate(env.command()))
    original, opened = next_bar(env, "110")
    executor.apply(
        executor.observe(
            order.order_id, account_id="paper", bar_observation_id=original, open_at=opened
        )
    )
    with sqlite3.connect(env.accounts.db_path) as db:
        for table in ("paper_orders", "paper_order_events", "paper_execution_fills", "paper_lots"):
            old = db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            assert old
            column = "frozen_sha256" if table == "paper_orders" else "payload_sha256"
            for sql in (
                f"INSERT OR REPLACE INTO {table} SELECT * FROM {table} LIMIT 1",
                f"UPDATE {table} SET {column}={column}",
                f"DELETE FROM {table}",
            ):
                with pytest.raises(sqlite3.IntegrityError):
                    db.execute(sql)
                assert db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() == old
