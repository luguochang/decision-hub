"""只在合成临时库直接注入数据，验证不可变账本与历史读取边界。"""

import hashlib
import json
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper.account import PaperAccountStore
from packages.core_v3.paper.position import PaperPosition
from tests.v3.paper.test_position import AT, mark, position


def seed_position(path: Path, value: PaperPosition) -> None:
    """测试夹具；生产没有无订单直接开仓的方法。"""
    raw = json.dumps(value.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(
            "INSERT INTO paper_positions VALUES (?,?,?,?,?,?,?)",
            (
                value.account_id,
                value.position_id,
                value.version,
                value.ledger_sequence,
                value.recorded_at.isoformat(),
                raw,
                hashlib.sha256(raw.encode()).hexdigest(),
            ),
        )


@pytest.mark.parametrize("table", ["paper_accounts", "paper_ledger", "paper_positions"])
@pytest.mark.parametrize("operation", ["update", "delete", "replace"])
def test_sql_cannot_change_delete_or_replace_prior_records(
    tmp_path: Path,
    table: str,
    operation: str,
) -> None:
    path = tmp_path / "paper.sqlite3"
    store = PaperAccountStore(path, clock=lambda: AT)
    store.create_account("paper", command_id="create-paper")
    seed_position(path, position())
    with sqlite3.connect(path) as db:
        before = db.execute(f"SELECT * FROM {table}").fetchall()
        with pytest.raises(sqlite3.IntegrityError):
            if operation == "update":
                db.execute(f"UPDATE {table} SET account_id=account_id")
            elif operation == "delete":
                db.execute(f"DELETE FROM {table}")
            else:
                db.execute(f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}")
        assert db.execute(f"SELECT * FROM {table}").fetchall() == before


@pytest.mark.parametrize("damage", ["payload", "hash", "sequence", "account_identity"])
def test_read_rejects_corrupt_ledger_even_after_sql_guards_are_removed(
    tmp_path: Path,
    damage: str,
) -> None:
    path = tmp_path / "paper.sqlite3"
    store = PaperAccountStore(path, clock=lambda: AT)
    store.create_account("paper", command_id="create-paper")
    with sqlite3.connect(path) as db:
        if damage == "account_identity":
            db.execute("DROP TRIGGER paper_accounts_no_update")
            db.execute("UPDATE paper_accounts SET created_at='2025-01-01T00:00:00+00:00'")
        else:
            db.execute("DROP TRIGGER paper_ledger_no_update")
            column, value = {
                "payload": ("payload_json", "{}"),
                "hash": ("entry_hash", "0" * 64),
                "sequence": ("sequence", 1),
            }[damage]
            db.execute(f"UPDATE paper_ledger SET {column}=?", (value,))
    with pytest.raises(CoreError) as failure:
        store.get_account("paper")
    assert failure.value.code is ErrorCode.REPLAY_MISMATCH


def test_position_ownership_is_enforced_by_a_composite_foreign_key(tmp_path: Path) -> None:
    path = tmp_path / "paper.sqlite3"
    store = PaperAccountStore(path, clock=lambda: AT)
    store.create_account("paper", command_id="create-paper")
    with pytest.raises(sqlite3.IntegrityError):
        seed_position(path, position().model_copy(update={"account_id": "foreign"}))
    assert store.positions("paper") == ()


def test_future_position_versions_are_not_visible_to_an_earlier_valuation(tmp_path: Path) -> None:
    path = tmp_path / "paper.sqlite3"
    store = PaperAccountStore(path, clock=lambda: AT)
    store.create_account("paper", command_id="create-paper")
    future = position().model_copy(update={"recorded_at": AT + timedelta(hours=1)})
    seed_position(path, future)
    assert store.value_account("paper", {}, as_of=AT).equity == "10000"
    assert store.positions("paper", as_of=AT) == ()
    assert store.get_position("paper", future.position_id) == future
    assert (
        store.value_account("paper", {future.position_id: mark()}, as_of=future.recorded_at).equity
        == "10100"
    )


def test_position_payload_hash_and_metadata_are_both_checked(tmp_path: Path) -> None:
    path = tmp_path / "paper.sqlite3"
    store = PaperAccountStore(path, clock=lambda: AT)
    store.create_account("paper", command_id="create-paper")
    seed_position(path, position())
    with sqlite3.connect(path) as db:
        db.execute("DROP TRIGGER paper_positions_no_update")
        db.execute("UPDATE paper_positions SET position_id='different'")
    with pytest.raises(CoreError) as failure:
        store.positions("paper")
    assert failure.value.code is ErrorCode.REPLAY_MISMATCH
