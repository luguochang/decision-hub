"""独立复核的真实业务回归：减仓释放与最终成交tick，不改变开仓门槛。"""

from datetime import timedelta
from decimal import Decimal

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.paper.order_models import ConfirmPaperOrder

from .test_order_fills import next_bar, services
from .test_order_support import OrderEnvironment, put_bar


@pytest.mark.parametrize("confirm_after_drop", [False, True])
def test_solvent_exit_releases_its_cost_margin_before_budget_check(
    order_environment: OrderEnvironment, confirm_after_drop: bool
) -> None:
    env = order_environment
    service, executor = services(env)
    opening = service.confirm(
        ConfirmPaperOrder.model_validate(env.command(requested_contracts="9000"))
    )
    reference, opened = next_bar(env, "100")
    entry = executor.apply(
        executor.observe(
            opening.order_id, account_id="paper", bar_observation_id=reference, open_at=opened
        )
    )
    position_id = entry.order.frozen.position_id
    if confirm_after_drop:
        reference, _ = next_bar(env, "80")
    env.reference_id = reference
    exiting = service.confirm(
        ConfirmPaperOrder.model_validate(
            env.command(
                requested_contracts="9000",
                reduce_only=True,
                position_id=position_id,
                mark_observation_ids={position_id: reference},
            )
        )
    )
    fallen, opened = next_bar(env, "80")
    result = executor.apply(
        executor.observe(
            exiting.order_id,
            account_id="paper",
            bar_observation_id=fallen,
            open_at=opened,
            mark_observation_ids={position_id: fallen},
        )
    )
    assert result.fill is not None and result.fill.realized_pnl == "-1800"
    account = env.accounts.get_account("paper")
    assert account is not None and Decimal(account.wallet_balance) == Decimal("8191.9")
    assert env.accounts.positions("paper") == () and account.order_margin == "0"


@pytest.mark.parametrize("kind", ["market", "limit"])
def test_final_fill_price_obeys_instrument_tick_without_rounding(
    order_environment: OrderEnvironment, kind: str
) -> None:
    env = order_environment
    service, executor = services(env)
    order = service.confirm(
        ConfirmPaperOrder.model_validate(
            env.command(
                kind=kind,
                limit_price="100" if kind == "limit" else None,
            )
        )
    )
    opened = env.clock.replace(second=0, microsecond=0) + timedelta(minutes=1)
    prices = ("99.99", "101", "99", "100.01")
    observation = put_bar(env, opened, prices=prices)
    env.clock = opened + timedelta(minutes=1, seconds=2)
    candidate = executor.observe(
        order.order_id, account_id="paper", bar_observation_id=observation, open_at=opened
    )
    with pytest.raises(CoreError):
        executor.apply(candidate)
    assert env.accounts.positions("paper") == ()
    assert executor.fills(order.order_id, account_id="paper") == ()
    assert service.get(order.order_id, account_id="paper") == order
