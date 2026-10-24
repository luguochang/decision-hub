"""同一成交事务的资金检查和新仓落账，不提供直接开仓公共入口。"""

import sqlite3
from datetime import datetime
from decimal import localcontext

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper import execution_storage, lots, storage
from packages.core_v3.paper.execution_models import PaperBar
from packages.core_v3.paper.fill_math import fee_for, margin_for
from packages.core_v3.paper.fill_records import LotState, PaperFill
from packages.core_v3.paper.instrument import base_quantity
from packages.core_v3.paper.ledger import entry_row, fill_entry
from packages.core_v3.paper.models import PAPER_CONTEXT, PaperAccount, decimal_text, digest, number
from packages.core_v3.paper.order_models import PaperOrder
from packages.core_v3.paper.order_validation import verified_marks
from packages.core_v3.paper.position import PaperPosition
from packages.core_v3.paper.reduction_budget import available_after_exit
from packages.core_v3.paper.valuation import value_account
from packages.core_v3.research.artifacts import ArtifactStore


def budgets(
    db: sqlite3.Connection,
    order: PaperOrder,
    price: str,
    marks: dict[str, str],
    artifacts: ArtifactStore,
    now: datetime,
) -> tuple[PaperAccount, str, str, str]:
    command, frozen = order.frozen.command, order.frozen
    account = storage.read_account(db, command.account_id)
    if account is None:
        raise ValueError("成交账户不存在。")
    positions = storage.read_positions(db, account, as_of=None, include_closed=False)
    known = verified_marks(artifacts, positions, marks, now)
    with localcontext(PAPER_CONTEXT):
        without_own = account.model_copy(
            update={
                "order_margin": decimal_text(number(account.order_margin) - number(order.reserved))
            }
        )
    valuation = value_account(without_own, positions, known, as_of=now)
    quantity = base_quantity(frozen.instrument.instrument, order.event.state.remaining_contracts)
    margin = margin_for(quantity_base=quantity, price=price, leverage=command.leverage)
    rate = (
        frozen.policy.fee_policy.taker_exit_rate
        if command.reduce_only
        else frozen.policy.fee_policy.taker_entry_rate
    )
    fee = fee_for(quantity_base=quantity, price=price, rate=rate)
    with localcontext(PAPER_CONTEXT):
        insufficient = number(valuation.available) < number(fee) + number(margin)
    if command.reduce_only:
        from packages.core_v3.paper.execution_reduction import owned_position

        position = owned_position(db, account, order, quantity)
        # 不增加仓位或信用；允许把已有亏损和真实退出费用记为负钱包。
        available_after_exit(
            db, position, quantity, price, fee, known[position.position_id], valuation
        )
        insufficient = False
    if insufficient:
        raise CoreError(
            ErrorCode.PAPER_INSUFFICIENT_EQUITY, "实际纸成交价所需权益不足，不缩量或提高杠杆。"
        )
    return account, quantity, margin, fee


def _opening_position(order: PaperOrder, fill: PaperFill, margin: str, basis: str) -> PaperPosition:
    command, frozen = order.frozen.command, order.frozen
    return PaperPosition(
        schema_version=2,
        account_id=command.account_id,
        position_id=frozen.position_id,
        version=1,
        ledger_sequence=fill.ledger_sequence,
        symbol=fill.symbol,
        side=command.side,
        quantity_base=fill.quantity_base,
        quantity_currency=frozen.instrument.instrument.base_currency,
        quantity_unit="base_asset",
        entry_price=fill.price,
        initial_margin=margin,
        leverage=command.leverage,
        realized_pnl="0",
        fees_paid=fill.fee,
        funding_net="0",
        status="open",
        opened_at=fill.effective_at,
        recorded_at=fill.recorded_at,
        closed_at=None,
        opening_order_id=order.order_id,
        opening_fill_id=fill.fill_id,
        report_id=command.report_id,
        plan_sha256=command.plan_sha256,
        instrument_observation_id=command.instrument_observation_id,
        quote_cost_basis=basis,
    )


def commit_open(
    db: sqlite3.Connection,
    order: PaperOrder,
    bar: PaperBar,
    *,
    candidate_id: str,
    price: str,
    rule: str,
    account: PaperAccount,
    quantity: str,
    margin: str,
    fee: str,
    now: datetime,
) -> PaperFill:
    from packages.core_v3.paper.fill_factory import make_fill

    fill = make_fill(
        order,
        bar,
        candidate_id=candidate_id,
        price=price,
        rule=rule,
        ledger_sequence=account.ledger_sequence + 1,
        quantity=quantity,
        fee=fee,
        now=now,
        realized_pnl="0",
        released_cost_basis="0",
    )
    ledger = fill_entry(
        account,
        operation_id="fill:" + fill.fill_id,
        order_id=order.order_id,
        fill_id=fill.fill_id,
        fee=fee,
        realized_pnl="0",
        reserve_delta=decimal_text(number(order.reserved).copy_negate()),
        recorded_at=now,
    )
    db.execute("INSERT INTO paper_ledger VALUES (?,?,?,?,?,?,?,?)", entry_row(ledger))
    execution_storage.insert_fill(db, fill)
    with localcontext(PAPER_CONTEXT):
        basis = decimal_text(number(quantity) * number(price))
    lots.append_lot(
        db,
        LotState(
            lot_id=digest(fill.fill_id),
            account_id=account.account_id,
            position_id=order.frozen.position_id,
            version=1,
            ledger_sequence=ledger.sequence,
            opening_fill_id=fill.fill_id,
            opened_at=bar.close_at,
            recorded_at=now,
            quantity_base=quantity,
            quote_cost_basis=basis,
        ),
    )
    execution_storage.append_position(db, _opening_position(order, fill, margin, basis))
    return fill
