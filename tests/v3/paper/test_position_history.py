"""持仓历史必须保留初始来源，按当时可见版本估值；全部样本为合成。"""

import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper.account import PaperAccountStore
from packages.core_v3.paper.valuation import check_available, value_account
from tests.v3.paper.test_ledger_integrity import seed_position
from tests.v3.paper.test_position import AT, account, mark, position


@pytest.mark.parametrize(
    "field,value",
    [
        ("opening_order_id", "another-order"),
        ("opening_fill_id", "another-fill"),
        ("instrument_observation_id", "another-instrument"),
        ("report_id", "another-report"),
        ("plan_sha256", "d" * 64),
        ("opened_at", AT - timedelta(seconds=1)),
    ],
)
def test_new_position_version_cannot_rewrite_its_original_identity(
    tmp_path: Path,
    field: str,
    value: object,
) -> None:
    path = tmp_path / "paper.sqlite3"
    store = PaperAccountStore(path, clock=lambda: AT - timedelta(hours=1))
    store.create_account("paper", command_id="create-paper")
    first = position()
    seed_position(path, first)
    changed = first.model_copy(
        update={"version": 2, "recorded_at": AT + timedelta(hours=1), field: value}
    )
    seed_position(path, changed)
    with pytest.raises(CoreError) as failure:
        store.positions("paper")
    assert failure.value.code is ErrorCode.REPLAY_MISMATCH


def test_last_visible_version_is_selected_before_filtering_closed_positions(tmp_path: Path) -> None:
    path = tmp_path / "paper.sqlite3"
    store = PaperAccountStore(path, clock=lambda: AT)
    store.create_account("paper", command_id="create-paper")
    first, closed_at = position(), AT + timedelta(hours=1)
    seed_position(path, first)
    closed = first.model_copy(
        update={
            "version": 2,
            "recorded_at": closed_at,
            "status": "closed",
            "closed_at": closed_at,
            "quantity_base": "0",
            "initial_margin": "0",
        }
    )
    seed_position(path, closed)
    assert store.positions("paper", as_of=AT) == (first,)
    assert store.positions("paper", as_of=closed_at) == ()
    assert store.positions("paper", include_closed=True, as_of=closed_at) == (closed,)
    with pytest.raises(CoreError) as failure:
        store.value_account("paper", {}, as_of=AT)
    assert failure.value.code is ErrorCode.FEATURE_NOT_FOUND
    assert store.value_account("paper", {}, as_of=closed_at).equity == "10000"
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM paper_positions").fetchone() == (2,)


def test_negative_equity_is_reported_without_a_floor_or_fake_leverage() -> None:
    state = position()
    balance = account().model_copy(update={"wallet_balance": "10"})
    quote = mark().model_copy(update={"price": "100"})
    result = value_account(balance, (state,), {state.position_id: quote}, as_of=AT)
    assert result.unrealized_pnl == "-990"
    assert result.equity == "-980" and result.available == "-1980"
    assert result.effective_leverage is None
    with pytest.raises(CoreError) as failure:
        check_available(result, required_margin="1", fee_reserve="0")
    assert failure.value.code is ErrorCode.PAPER_INSUFFICIENT_EQUITY
