"""只投影本次减仓后的权益占用，不预先写入lot、现金或持仓。"""

import sqlite3
from decimal import Decimal, localcontext

from packages.core_v3.paper import lots
from packages.core_v3.paper.ledger import mismatch
from packages.core_v3.paper.models import PAPER_CONTEXT, number
from packages.core_v3.paper.position import PaperPosition, PositionMark
from packages.core_v3.paper.valuation import AccountValuation


def available_after_exit(
    db: sqlite3.Connection,
    position: PaperPosition,
    quantity: str,
    price: str,
    fee: str,
    mark: PositionMark,
    valuation: AccountValuation,
) -> Decimal:
    old_lots = lots.read_lots(db, position.account_id, position.position_id)
    with localcontext(PAPER_CONTEXT):
        total = sum((number(lot.quantity_base) for lot in old_lots), start=number("0"))
        cost = sum((number(lot.quote_cost_basis) for lot in old_lots), start=number("0"))
    if (
        total != number(position.quantity_base)
        or position.quote_cost_basis is None
        or cost != number(position.quote_cost_basis)
    ):
        raise mismatch("position_lot_quantity_or_cost")
    # 此函数只生成并丢弃内存中的lot投影；实际版本由成交事务另行追加。
    _, released, realized = lots.reduce_lots(
        db,
        account_id=position.account_id,
        position_id=position.position_id,
        side=position.side,
        quantity_base=quantity,
        price=price,
        ledger_sequence=position.ledger_sequence + 1,
        recorded_at=valuation.as_of,
    )
    with localcontext(PAPER_CONTEXT):
        removed_pnl = (number(quantity) * number(mark.price) - number(released)) * (
            1 if position.side == "long" else -1
        )
        return (
            number(valuation.available)
            + number(released) / number(position.leverage)
            + number(realized)
            - removed_pnl
            - number(fee)
        )
