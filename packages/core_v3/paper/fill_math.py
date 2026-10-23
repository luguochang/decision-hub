"""固定Decimal50的独立数量和quote cost basis数学，不创建任何成交。"""

from decimal import Decimal, localcontext

from packages.core_v3.paper.execution_models import CostBasisAllocation
from packages.core_v3.paper.models import PAPER_CONTEXT, decimal_text, number


def _positive(value: object) -> Decimal:
    if not isinstance(value, str) or number(value) <= 0:
        raise ValueError("显式基础币数量、价格和杠杆必须为正十进制原文。")
    return number(value)


def margin_for(*, quantity_base: object, price: object, leverage: object) -> str:
    quantity, entry, multiple = (_positive(value) for value in (quantity_base, price, leverage))
    with localcontext(PAPER_CONTEXT):
        return decimal_text(quantity * entry / multiple)


def fee_for(*, quantity_base: object, price: object, rate: object) -> str:
    quantity, entry = _positive(quantity_base), _positive(price)
    if not isinstance(rate, str) or number(rate) < 0:
        raise ValueError("费用政策必须明确且为非负十进制原文。")
    with localcontext(PAPER_CONTEXT):
        return decimal_text(quantity * entry * number(rate))


def realized_for(*, side: str, quantity_base: object, entry: object, exit: object) -> str:
    if side not in {"long", "short"}:
        raise ValueError("收益方向必须明确。")
    quantity, opened, closed = (_positive(value) for value in (quantity_base, entry, exit))
    with localcontext(PAPER_CONTEXT):
        return decimal_text(quantity * (closed - opened) * (1 if side == "long" else -1))


def allocate_cost_basis(
    *,
    side: str,
    quantity_base: str,
    quote_cost_basis: str,
    reduce_quantity: str,
    exit_price: str,
) -> CostBasisAllocation:
    if side not in {"long", "short"}:
        raise ValueError("分笔收益方向必须明确。")
    quantity, basis, reduced, closed = (
        _positive(value) for value in (quantity_base, quote_cost_basis, reduce_quantity, exit_price)
    )
    if reduced > quantity:
        raise ValueError("退出数量不能越过剩余lot，也不能反向开仓。")
    with localcontext(PAPER_CONTEXT):
        released = basis if reduced == quantity else basis * reduced / quantity
        realized = (reduced * closed - released) * (1 if side == "long" else -1)
        return CostBasisAllocation(
            reduced_quantity=reduce_quantity,
            remaining_quantity=decimal_text(quantity - reduced),
            released_cost=decimal_text(released),
            remaining_cost=decimal_text(basis - released),
            realized_pnl=decimal_text(realized),
        )
