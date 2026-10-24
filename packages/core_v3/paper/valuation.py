"""权益只合计已记现金及当时可知的未实现盈亏，保证金仅占用可用权益。"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal, DecimalException, localcontext
from typing import Literal, Self

from pydantic import model_validator

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper.models import (
    PAPER_CONTEXT,
    DecimalText,
    NonnegativeText,
    PaperAccount,
    PaperModel,
    PositiveText,
    decimal_text,
    number,
    utc,
)
from packages.core_v3.paper.position import PaperPosition, PositionMark


class AccountValuation(PaperModel):
    schema_version: Literal[1] = 1
    account_id: str
    currency: Literal["USDT"] = "USDT"
    as_of: datetime
    wallet_balance: DecimalText
    unrealized_pnl: DecimalText
    equity: DecimalText
    available: DecimalText
    position_margin: NonnegativeText
    order_margin: NonnegativeText
    gross_notional: NonnegativeText
    effective_leverage: PositiveText | Literal["0"] | None
    marks: tuple[PositionMark, ...]
    zero_basis: Literal["empty_positions_and_orders"] | None

    @model_validator(mode="after")
    def accounting_identity(self) -> Self:
        with localcontext(PAPER_CONTEXT):
            equity = number(self.wallet_balance) + number(self.unrealized_pnl)
            margin, reserved = number(self.position_margin), number(self.order_margin)
            notional = number(self.gross_notional)
            leverage = None if equity <= 0 else decimal_text(notional / equity)
            empty = (
                not self.marks
                and margin == reserved == notional == 0
                and number(self.unrealized_pnl) == 0
            )
            if (
                number(self.equity) != equity
                or number(self.available) != equity - margin - reserved
                or self.effective_leverage != leverage
                or self.zero_basis != ("empty_positions_and_orders" if empty else None)
            ):
                raise ValueError("PAPER 权益、可用金额、杠杆或空集合说明与账务计算不一致。")
        return self


def _invalid(reason: str) -> CoreError:
    return CoreError(ErrorCode.REPLAY_MISMATCH, "PAPER 估值身份、单位或时点不一致。", reason=reason)


def _terms(
    account: PaperAccount,
    states: Sequence[PaperPosition],
    marks: Mapping[str, PositionMark],
    as_of: datetime,
) -> tuple[Decimal, Decimal, Decimal, tuple[PositionMark, ...]]:
    pnl, margin, notional = Decimal(0), Decimal(0), Decimal(0)
    used: list[PositionMark] = []
    seen: set[str] = set()
    for supplied in states:
        state = PaperPosition.model_validate(supplied.model_dump())
        if (
            state.account_id != account.account_id
            or state.position_id in seen
            or state.recorded_at > as_of
            or state.opened_at < account.created_at
            or state.ledger_sequence > account.ledger_sequence
        ):
            raise _invalid("position_identity_or_time")
        seen.add(state.position_id)
        if state.status == "closed":
            continue
        if state.position_id not in marks:
            raise CoreError(
                ErrorCode.FEATURE_NOT_FOUND,
                "持仓缺少实际估值行情。",
                position_id=state.position_id,
                reason="position_mark_missing",
            )
        quote = PositionMark.model_validate(marks[state.position_id].model_dump())
        if quote.symbol != state.symbol or quote.known_at > as_of:
            raise _invalid("mark_identity_or_time")
        quantity, price = number(state.quantity_base), number(quote.price)
        cost = (
            quantity * number(state.entry_price)
            if state.quote_cost_basis is None
            else number(state.quote_cost_basis)
        )
        pnl += (1 if state.side == "long" else -1) * (quantity * price - cost)
        margin += number(state.initial_margin)
        notional += quantity * price
        used.append(quote)
    return pnl, margin, notional, tuple(used)


def value_account(
    account: PaperAccount,
    positions: Sequence[PaperPosition],
    marks: Mapping[str, PositionMark],
    *,
    as_of: datetime,
) -> AccountValuation:
    try:
        state = PaperAccount.model_validate(account.model_dump())
        as_of = utc(as_of)
        if state.ledger_recorded_at is not None and state.ledger_recorded_at > as_of:
            raise _invalid("account_cash_from_future")
        if as_of < state.created_at:
            raise CoreError(
                ErrorCode.STAGE_TRANSITION_INVALID,
                "该时点 PAPER 账户尚不存在。",
                account_id=state.account_id,
                reason="account_not_created_yet",
            )
        with localcontext(PAPER_CONTEXT):
            pnl, margin, notional, used = _terms(state, positions, marks, as_of)
            equity = number(state.wallet_balance) + pnl
            available = equity - margin - number(state.order_margin)
            leverage = None if equity <= 0 else decimal_text(notional / equity)
            return AccountValuation(
                account_id=state.account_id,
                as_of=as_of,
                wallet_balance=state.wallet_balance,
                unrealized_pnl=decimal_text(pnl),
                equity=decimal_text(equity),
                available=decimal_text(available),
                position_margin=decimal_text(margin),
                order_margin=state.order_margin,
                gross_notional=decimal_text(notional),
                effective_leverage=leverage,
                marks=used,
                zero_basis="empty_positions_and_orders"
                if not used and number(state.order_margin) == 0
                else None,
            )
    except (ValueError, DecimalException) as error:
        raise _invalid("invalid_valuation_inputs") from error


def check_available(
    valuation: AccountValuation,
    *,
    required_margin: str,
    fee_reserve: str,
) -> None:
    value = AccountValuation.model_validate(valuation.model_dump())
    with localcontext(PAPER_CONTEXT):
        required, fee = number(required_margin), number(fee_reserve)
        if required <= 0 or fee < 0:
            raise ValueError("下单保证金必须为正，保留手续费不能为负。")
        if number(value.available) < required + fee or number(value.equity) <= 0:
            raise CoreError(
                ErrorCode.PAPER_INSUFFICIENT_EQUITY,
                "PAPER 可用权益不足。",
                account_id=value.account_id,
                available=value.available,
                required_margin=required_margin,
                fee_reserve=fee_reserve,
            )
