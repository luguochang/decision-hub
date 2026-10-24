"""减仓只消耗同账户既有lot；PnL、fee、余量和现金一次提交。"""

import sqlite3
from datetime import datetime
from decimal import localcontext

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper import execution_storage, lots, storage
from packages.core_v3.paper.execution_models import PaperBar
from packages.core_v3.paper.fill_records import PaperFill
from packages.core_v3.paper.ledger import entry_row, fill_entry, mismatch
from packages.core_v3.paper.models import PAPER_CONTEXT, PaperAccount, decimal_text, number
from packages.core_v3.paper.order_models import PaperOrder
from packages.core_v3.paper.position import PaperPosition


def owned_position(
    db: sqlite3.Connection, account: PaperAccount, order: PaperOrder, quantity: str
) -> PaperPosition:
    command = order.frozen.command
    positions = storage.read_positions(db, account, as_of=None, include_closed=False)
    position = next(
        (item for item in positions if item.position_id == order.frozen.position_id), None
    )
    if position is None:
        raise CoreError(ErrorCode.PAPER_POSITION_NOT_FOUND, "减仓持仓已不存在，不能反向开仓。")
    if (position.side, position.report_id, position.plan_sha256) != (
        command.side,
        command.report_id,
        command.plan_sha256,
    ) or number(quantity) > number(position.quantity_base):
        raise CoreError(ErrorCode.STAGE_TRANSITION_INVALID, "减仓数量或持仓归属已经变化。")
    old_lots = lots.read_lots(db, command.account_id, position.position_id)
    with localcontext(PAPER_CONTEXT):
        total = sum((number(lot.quantity_base) for lot in old_lots), start=number("0"))
        cost = sum((number(lot.quote_cost_basis) for lot in old_lots), start=number("0"))
    if (
        total != number(position.quantity_base)
        or position.quote_cost_basis is None
        or cost != number(position.quote_cost_basis)
    ):
        raise mismatch("position_lot_quantity_or_cost")
    return position


def _reduced_position(position: PaperPosition, fill: PaperFill) -> PaperPosition:
    with localcontext(PAPER_CONTEXT):
        remaining = decimal_text(number(position.quantity_base) - number(fill.quantity_base))
        cost = decimal_text(
            number(position.quote_cost_basis or "0") - number(fill.released_cost_basis)
        )
        updates = {
            "version": position.version + 1,
            "ledger_sequence": fill.ledger_sequence,
            "quantity_base": remaining,
            "quote_cost_basis": cost,
            "initial_margin": decimal_text(number(cost) / number(position.leverage)),
            "realized_pnl": decimal_text(number(position.realized_pnl) + number(fill.realized_pnl)),
            "fees_paid": decimal_text(number(position.fees_paid) + number(fill.fee)),
            "recorded_at": fill.recorded_at,
            "status": "closed" if number(remaining) == 0 else "open",
            "closed_at": fill.effective_at if number(remaining) == 0 else None,
        }
    return PaperPosition.model_validate(
        position.model_copy(update=updates).model_dump(mode="python")
    )


def commit_reduce(
    db: sqlite3.Connection,
    order: PaperOrder,
    bar: PaperBar,
    *,
    candidate_id: str,
    price: str,
    rule: str,
    account: PaperAccount,
    quantity: str,
    fee: str,
    now: datetime,
) -> PaperFill:
    from packages.core_v3.paper.fill_factory import make_fill

    position = owned_position(db, account, order, quantity)
    updates, released, realized = lots.reduce_lots(
        db,
        account_id=account.account_id,
        position_id=position.position_id,
        side=order.frozen.command.side,
        quantity_base=quantity,
        price=price,
        ledger_sequence=account.ledger_sequence + 1,
        recorded_at=now,
    )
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
        realized_pnl=realized,
        released_cost_basis=released,
    )
    ledger = fill_entry(
        account,
        operation_id="fill:" + fill.fill_id,
        order_id=order.order_id,
        fill_id=fill.fill_id,
        fee=fee,
        realized_pnl=realized,
        reserve_delta=decimal_text(number(order.reserved).copy_negate()),
        recorded_at=now,
    )
    db.execute("INSERT INTO paper_ledger VALUES (?,?,?,?,?,?,?,?)", entry_row(ledger))
    for lot in updates:
        lots.append_lot(db, lot)
    execution_storage.append_position(db, _reduced_position(position, fill))
    execution_storage.insert_fill(db, fill)
    return fill
