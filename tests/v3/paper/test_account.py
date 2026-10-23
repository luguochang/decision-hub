"""PRIVATE_PREPARATION：真实临时库账户，非正式 PAPER 成交。"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper.account import PaperAccountStore

CREATED = datetime(2026, 1, 1, 12, tzinfo=UTC)


def test_initial_credit_is_exact_once_after_reopen_without_a_second_clock(
    tmp_path: Path,
) -> None:
    path = tmp_path / "paper.sqlite3"
    store = PaperAccountStore(path, clock=lambda: CREATED)
    first = store.create_account("paper", command_id="create-paper")
    assert first.currency == "USDT" and first.wallet_balance == "10000"
    assert first.created_at == CREATED and first.ledger_sequence == 0

    def unexpected_clock() -> datetime:
        raise AssertionError("an idempotent repeat must reuse the original creation time")

    reopened = PaperAccountStore(path, clock=unexpected_clock)
    assert reopened.create_account("paper", command_id="create-paper") == first
    assert reopened.get_account("paper") == first
    assert len(reopened.ledger("paper")) == 1
    assert reopened.positions("paper") == ()
    valued = reopened.value_account("paper", {}, as_of=CREATED)
    assert valued.wallet_balance == valued.equity == valued.available == "10000"
    assert valued.unrealized_pnl == valued.position_margin == valued.order_margin == "0"
    assert valued.zero_basis == "empty_positions_and_orders"


@pytest.mark.parametrize(
    ("account_id", "command_id"),
    [("paper", "different-command"), ("different-account", "create-paper")],
)
def test_creation_identity_conflict_cannot_add_another_credit(
    tmp_path: Path, account_id: str, command_id: str
) -> None:
    store = PaperAccountStore(tmp_path / "paper.sqlite3", clock=lambda: CREATED)
    original = store.create_account("paper", command_id="create-paper")
    with pytest.raises(CoreError) as failure:
        store.create_account(account_id, command_id=command_id)
    assert failure.value.code is ErrorCode.STAGE_TRANSITION_INVALID
    assert store.get_account("paper") == original
    assert len(store.ledger("paper")) == 1
    assert store.get_account("different-account") is None


def test_valuation_cannot_use_an_account_before_it_existed(tmp_path: Path) -> None:
    store = PaperAccountStore(tmp_path / "paper.sqlite3", clock=lambda: CREATED)
    store.create_account("paper", command_id="create-paper")
    with pytest.raises(CoreError) as failure:
        store.value_account("paper", {}, as_of=CREATED - timedelta(microseconds=1))
    assert failure.value.code is ErrorCode.STAGE_TRANSITION_INVALID
    assert store.value_account("paper", {}, as_of=CREATED).equity == "10000"


def test_missing_position_and_account_are_explicit(tmp_path: Path) -> None:
    store = PaperAccountStore(tmp_path / "paper.sqlite3", clock=lambda: CREATED)
    store.create_account("paper", command_id="create-paper")
    assert store.get_account("missing") is None
    with pytest.raises(CoreError) as failure:
        store.get_position("paper", "missing")
    assert failure.value.code is ErrorCode.PAPER_POSITION_NOT_FOUND
    with pytest.raises(CoreError) as failure:
        store.value_account("missing", {}, as_of=CREATED)
    assert failure.value.code is ErrorCode.STAGE_TRANSITION_INVALID
