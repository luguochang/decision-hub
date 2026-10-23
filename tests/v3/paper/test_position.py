"""人工可核算的线性合约数学；样本全为合成，不计实际成交。"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper.models import PaperAccount
from packages.core_v3.paper.position import PaperPosition, PositionMark
from packages.core_v3.paper.valuation import check_available, value_account

AT = datetime(2026, 1, 1, 12, tzinfo=UTC)


def account() -> PaperAccount:
    return PaperAccount(
        account_id="paper",
        currency="USDT",
        initial_balance="10000",
        created_at=AT,
        creation_command_id="create-paper",
        creation_payload_sha256="a" * 64,
        wallet_balance="10000",
        order_margin="0",
        ledger_sequence=0,
        ledger_hash="b" * 64,
    )


def position(side: str = "long") -> PaperPosition:
    return PaperPosition.model_validate(
        {
            "account_id": "paper",
            "position_id": "synthetic-position",
            "version": 1,
            "ledger_sequence": 0,
            "symbol": "BTC-USDT-PERP",
            "side": side,
            "quantity_base": "0.1",
            "quantity_currency": "BTC",
            "quantity_unit": "base_asset",
            "entry_price": "10000",
            "initial_margin": "1000",
            "leverage": "1",
            "realized_pnl": "0",
            "fees_paid": "0.5",
            "funding_net": "-0.1",
            "status": "open",
            "opened_at": AT,
            "recorded_at": AT,
            "closed_at": None,
            "opening_order_id": "synthetic-order",
            "opening_fill_id": "synthetic-fill",
            "report_id": "synthetic-report",
            "plan_sha256": "c" * 64,
            "instrument_observation_id": "synthetic-instrument",
        }
    )


def mark() -> PositionMark:
    return PositionMark(
        symbol="BTC-USDT-PERP",
        quantity_currency="BTC",
        price="11000",
        price_unit="USDT_per_base_asset",
        event_time=AT,
        known_at=AT,
        source_id="synthetic-mark",
        artifact_observation_id="synthetic-mark-observation",
    )


@pytest.mark.parametrize(
    ("side", "pnl", "equity", "available"),
    [
        ("long", "100", "10100", "9100"),
        ("short", "-100", "9900", "8900"),
    ],
)
def test_unrealized_pnl_margin_and_fees_are_not_counted_twice(
    side: str,
    pnl: str,
    equity: str,
    available: str,
) -> None:
    state = position(side)
    result = value_account(account(), (state,), {state.position_id: mark()}, as_of=AT)
    assert result.unrealized_pnl == pnl and result.equity == equity
    assert result.available == available and result.gross_notional == "1100"
    assert result.wallet_balance == "10000" and result.position_margin == "1000"
    assert result.zero_basis is None


def test_decimal_precision_is_independent_of_the_callers_context() -> None:
    state = position().model_copy(
        update={
            "quantity_base": "0.1234567890123456789",
            "entry_price": "10",
            "initial_margin": "1.234567890123456789",
        }
    )
    quote = mark().model_copy(update={"price": "10.0000000001"})
    expected = Decimal("0.00000000001234567890123456789")
    with localcontext() as context:
        context.prec = 3
        result = value_account(account(), (state,), {state.position_id: quote}, as_of=AT)
    assert Decimal(result.unrealized_pnl) == expected


@pytest.mark.parametrize("damage", ["missing", "foreign", "future", "future_position"])
def test_missing_wrong_or_future_inputs_do_not_create_an_equity_estimate(damage: str) -> None:
    state, quote = position(), mark()
    if damage == "foreign":
        quote = quote.model_copy(update={"symbol": "ETH-USDT-PERP", "quantity_currency": "ETH"})
    if damage == "future":
        quote = quote.model_copy(update={"known_at": AT + timedelta(microseconds=1)})
    if damage == "future_position":
        state = state.model_copy(update={"recorded_at": AT + timedelta(microseconds=1)})
    with pytest.raises(CoreError) as failure:
        value_account(
            account(),
            (state,),
            {}
            if damage == "missing"
            else {
                state.position_id: quote,
            },
            as_of=AT,
        )
    assert failure.value.code in (ErrorCode.FEATURE_NOT_FOUND, ErrorCode.REPLAY_MISMATCH)


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-Infinity", True, 0.1])
def test_mark_requires_finite_decimal_text(bad: object) -> None:
    data: dict[str, object] = mark().model_dump()
    data["price"] = bad
    with pytest.raises(ValidationError):
        PositionMark.model_validate(data)


def test_units_and_market_timestamps_must_be_explicit_and_consistent() -> None:
    with pytest.raises(ValidationError):
        PositionMark.model_validate({**mark().model_dump(), "quantity_currency": "ETH"})
    with pytest.raises(ValidationError):
        PositionMark.model_validate({**mark().model_dump(), "known_at": AT - timedelta(seconds=1)})
    with pytest.raises(ValidationError):
        PaperPosition.model_validate({**position().model_dump(), "version": True})


def test_insufficient_equity_never_silently_scales_the_requested_risk() -> None:
    state = position()
    result = value_account(account(), (state,), {state.position_id: mark()}, as_of=AT)
    check_available(result, required_margin="9100", fee_reserve="0")
    with pytest.raises(CoreError) as failure:
        check_available(result, required_margin="9100", fee_reserve="0.00000001")
    assert failure.value.code is ErrorCode.PAPER_INSUFFICIENT_EQUITY


@pytest.mark.parametrize("changed_field", ["available", "equity"])
def test_risk_check_rejects_an_inconsistent_copied_valuation(changed_field: str) -> None:
    state = position()
    result = value_account(account(), (state,), {state.position_id: mark()}, as_of=AT)
    changed = result.model_copy(update={changed_field: "1000000"})
    with pytest.raises(ValidationError):
        check_available(changed, required_margin="999999", fee_reserve="0")


@pytest.mark.parametrize("raw_zero", ["0.00", "0E-8", "-0"])
def test_decimal_zero_reserve_preserves_text_and_empty_account_arithmetic(raw_zero: str) -> None:
    state = account().model_copy(update={"order_margin": raw_zero})
    result = value_account(state, (), {}, as_of=AT)
    assert result.wallet_balance == result.equity == result.available == "10000"
    assert result.zero_basis == "empty_positions_and_orders"
    assert result.order_margin == raw_zero


@pytest.mark.parametrize("damage", ["predates_account", "future_ledger"])
def test_position_must_belong_to_the_accounts_lifetime_and_known_ledger(damage: str) -> None:
    changes = (
        {"opened_at": AT - timedelta(days=1)}
        if damage == "predates_account"
        else {"ledger_sequence": 1}
    )
    state = position().model_copy(update=changes)
    with pytest.raises(CoreError) as failure:
        value_account(account(), (state,), {state.position_id: mark()}, as_of=AT)
    assert failure.value.code is ErrorCode.REPLAY_MISMATCH
