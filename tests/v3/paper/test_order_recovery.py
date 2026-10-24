"""真实临时进程提交前kill、提交后丢ACK与竞争，三者不重复成交。"""

import json
import sqlite3
from pathlib import Path

import pytest

from packages.core_v3.paper.fill_records import ExecutionResult
from packages.core_v3.paper.order_models import ConfirmPaperOrder

from .test_account_process_support import stop_child, wait_signal
from .test_order_fills import next_bar, services
from .test_order_process_support import start_child
from .test_order_support import OrderEnvironment


@pytest.mark.parametrize("mode", ["before_commit", "after_commit"])
def test_process_death_at_commit_boundary_does_not_leave_half_or_duplicate_fill(
    order_environment: OrderEnvironment,
    tmp_path: Path,
    mode: str,
) -> None:
    env = order_environment
    service, executor = services(env)
    order = service.confirm(ConfirmPaperOrder.model_validate(env.command()))
    observation, opened = next_bar(env, "110")
    candidate = executor.observe(
        order.order_id, account_id="paper", bar_observation_id=observation, open_at=opened
    )
    signal, go = tmp_path / "boundary", tmp_path / "go"
    process = start_child(
        env.accounts.db_path,
        env.artifacts.directory,
        env.reports.directory,
        candidate,
        signal,
        go,
        mode,
    )
    try:
        wait_signal(signal, process)
        assert json.loads(signal.read_text())["pid"] == process.pid
        stop_child(process)
        with sqlite3.connect(env.accounts.db_path.as_uri() + "?mode=ro", uri=True) as db:
            counts = tuple(
                db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in (
                    "paper_ledger",
                    "paper_execution_fills",
                    "paper_positions",
                    "paper_lots",
                )
            )
        assert counts == ((2, 0, 0, 0) if mode == "before_commit" else (3, 1, 1, 1))
        recovered = executor.apply(candidate)
        assert recovered.fill is not None and recovered.order.status == "filled"
        account = env.accounts.get_account("paper")
        assert (
            account is not None
            and account.wallet_balance == "9999.99945"
            and account.order_margin == "0"
        )
        assert len(executor.fills(order.order_id, account_id="paper")) == 1
    finally:
        stop_child(process)


def test_two_real_processes_apply_the_same_candidate_once(
    order_environment: OrderEnvironment, tmp_path: Path
) -> None:
    env = order_environment
    service, executor = services(env)
    order = service.confirm(ConfirmPaperOrder.model_validate(env.command()))
    observation, opened = next_bar(env, "110")
    candidate = executor.observe(
        order.order_id, account_id="paper", bar_observation_id=observation, open_at=opened
    )
    go = tmp_path / "go"
    children = [
        start_child(
            env.accounts.db_path,
            env.artifacts.directory,
            env.reports.directory,
            candidate,
            tmp_path / f"ready-{index}",
            go,
            "race",
        )
        for index in range(2)
    ]
    try:
        for index, child in enumerate(children):
            signal = tmp_path / f"ready-{index}"
            wait_signal(signal, child)
            assert json.loads(signal.read_text())["pid"] == child.pid
        go.write_bytes(b"go")
        results: list[ExecutionResult] = []
        for child in children:
            output, error = child.communicate(timeout=15)
            assert child.returncode == 0, error
            results.append(ExecutionResult.model_validate_json(output))
        assert results[0] == results[1]
        assert len(executor.fills(order.order_id, account_id="paper")) == 1
    finally:
        for child in children:
            stop_child(child)
