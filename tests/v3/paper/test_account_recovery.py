"""创建竞争、提交前实际 kill、提交后丢 ACK，均使用真实临时文件和实际子进程。"""

import json
import sqlite3
from pathlib import Path

import pytest

from packages.core_v3.paper.account import PaperAccountStore
from packages.core_v3.paper.models import PaperAccount
from tests.v3.paper.test_account import CREATED
from tests.v3.paper.test_account_process_support import start_child, stop_child, wait_signal


def test_two_real_processes_create_one_account_and_one_initial_credit(tmp_path: Path) -> None:
    path, go = tmp_path / "paper.sqlite3", tmp_path / "go"
    PaperAccountStore(path, clock=lambda: CREATED)
    children = [start_child(path, tmp_path / f"ready-{index}", go, "race") for index in range(2)]
    try:
        for index, process in enumerate(children):
            signal = tmp_path / f"ready-{index}"
            wait_signal(signal, process)
            assert json.loads(signal.read_text())["pid"] == process.pid
        go.write_bytes(b"go")
        results: list[PaperAccount] = []
        for process in children:
            out, error = process.communicate(timeout=15)
            assert process.returncode == 0, error
            results.append(PaperAccount.model_validate_json(out))
        assert results[0] == results[1]
        store = PaperAccountStore(path, clock=lambda: CREATED)
        assert store.get_account("paper") == results[0]
        assert len(store.ledger("paper")) == 1
    finally:
        for process in children:
            stop_child(process)


@pytest.mark.parametrize("mode", ["before_commit", "after_commit"])
def test_real_process_death_recovers_without_partial_or_duplicate_credit(
    tmp_path: Path,
    mode: str,
) -> None:
    path, signal, go = tmp_path / "paper.sqlite3", tmp_path / "boundary", tmp_path / "go"
    PaperAccountStore(path, clock=lambda: CREATED)
    process = start_child(path, signal, go, mode)
    try:
        wait_signal(signal, process)
        assert json.loads(signal.read_text())["pid"] == process.pid
        stop_child(process)
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
            counts = tuple(
                db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("paper_accounts", "paper_ledger", "paper_positions")
            )
        assert counts == ((0, 0, 0) if mode == "before_commit" else (1, 1, 0))
        store = PaperAccountStore(path, clock=lambda: CREATED)
        assert (store.get_account("paper") is None) == (mode == "before_commit")
        created = store.create_account("paper", command_id="create-paper")
        assert created.wallet_balance == "10000" and created.created_at == CREATED
        assert len(store.ledger("paper")) == 1
    finally:
        stop_child(process)
