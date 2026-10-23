"""纯数学测试不产生订单、持仓或虚构的部分流动性。"""

from decimal import Decimal, localcontext

import pytest

from packages.core_v3.paper.fill_math import allocate_cost_basis, fee_for, margin_for, realized_for


def test_fixed_decimal_context_is_independent_of_callers_and_inverse_rounding() -> None:
    with localcontext() as caller:
        caller.prec = 3
        assert margin_for(quantity_base="0.1", price="10000", leverage="3") == (
            "333.33333333333333333333333333333333333333333333333"
        )
        assert fee_for(quantity_base="0.1", price="10000", rate="0.0005") == "0.5"
    assert realized_for(side="long", quantity_base="0.1", entry="10000", exit="11000") == "100"
    assert realized_for(side="short", quantity_base="0.1", entry="10000", exit="11000") == "-100"


def test_individual_lot_cost_basis_preserves_last_remainder_without_rounded_average() -> None:
    first = allocate_cost_basis(
        side="long",
        quantity_base="3",
        quote_cost_basis="1000",
        reduce_quantity="1",
        exit_price="400",
    )
    final = allocate_cost_basis(
        side="long",
        quantity_base=first.remaining_quantity,
        quote_cost_basis=first.remaining_cost,
        reduce_quantity="2",
        exit_price="400",
    )
    with localcontext() as context:
        context.prec = 50
        assert Decimal(first.released_cost) + Decimal(final.released_cost) == Decimal("1000")
        assert Decimal(first.realized_pnl) + Decimal(final.realized_pnl) == Decimal("200")
    assert final.remaining_quantity == final.remaining_cost == "0"


@pytest.mark.parametrize("bad", ["0", "-1", "NaN", "Infinity", True, 1.0])
def test_margin_rejects_missing_or_nonpositive_units(bad: object) -> None:
    with pytest.raises(ValueError):
        margin_for(quantity_base=bad, price="100", leverage="1")
