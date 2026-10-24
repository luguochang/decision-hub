"""合成完整bar的原子现金、费用、lot与持仓，不计正式交易样本。"""

from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from packages.core_v3.errors import CoreError, ErrorCode

from .test_order_support import OrderEnvironment, put_bar


def services(env: OrderEnvironment):
    from packages.core_v3.paper.execution import OrderExecutor
    from packages.core_v3.paper.order import OrderService

    service = OrderService(
        env.accounts, artifacts=env.artifacts, reports=env.reports, clock=env.now
    )
    return service, OrderExecutor(service)


def next_bar(env: OrderEnvironment, price: str) -> tuple[str, datetime]:
    opened = env.clock.replace(second=0, microsecond=0) + timedelta(minutes=1)
    original = put_bar(env, opened, price)
    env.clock = opened + timedelta(minutes=1, seconds=2)
    return original, opened


def test_market_fill_commits_one_fee_lot_position_and_cash_after_ack_loss(
    order_environment: OrderEnvironment,
) -> None:
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service, executor = services(env)
    order = service.confirm(ConfirmPaperOrder.model_validate(env.command()))
    confirmed_at = env.clock
    observation, opened = next_bar(env, "110")
    candidate = executor.observe(
        order.order_id, account_id="paper", bar_observation_id=observation, open_at=opened
    )
    result = executor.apply(candidate)
    assert result.fill is not None and result.order.status == "filled"
    assert executor.apply(candidate) == result
    assert len(executor.fills(order.order_id, account_id="paper")) == 1
    account = env.accounts.get_account("paper")
    positions = env.accounts.positions("paper")
    assert (
        account is not None
        and account.wallet_balance == "9999.99945"
        and account.order_margin == "0"
    )
    assert len(positions) == 1 and positions[0].quantity_base == "0.01"
    assert Decimal(positions[0].initial_margin) == Decimal("1.1")
    old = env.accounts.get_account("paper", as_of=confirmed_at)
    assert (
        old is not None
        and old.wallet_balance == "10000"
        and Decimal(old.order_margin) == Decimal("1.0005")
    )
    assert env.accounts.positions("paper", as_of=confirmed_at) == ()
    assert result.fill.basis == "paper_bar_policy_not_exchange_fill"


def test_cancel_wins_over_an_already_calculated_fill_candidate(
    order_environment: OrderEnvironment,
) -> None:
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service, executor = services(env)
    order = service.confirm(ConfirmPaperOrder.model_validate(env.command()))
    observation, opened = next_bar(env, "110")
    candidate = executor.observe(
        order.order_id, account_id="paper", bar_observation_id=observation, open_at=opened
    )
    service.cancel(order.order_id, account_id="paper", command_id=str(uuid4()))
    with pytest.raises(CoreError):
        executor.apply(candidate)
    assert executor.fills(order.order_id, account_id="paper") == ()
    assert env.accounts.positions("paper") == ()


def test_market_gap_insufficient_equity_rejects_and_releases_without_resizing(
    order_environment: OrderEnvironment,
) -> None:
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service, executor = services(env)
    order = service.confirm(
        ConfirmPaperOrder.model_validate(env.command(requested_contracts="9000"))
    )
    observation, opened = next_bar(env, "120")
    candidate = executor.observe(
        order.order_id, account_id="paper", bar_observation_id=observation, open_at=opened
    )
    with pytest.raises(CoreError) as failure:
        executor.apply(candidate)
    assert failure.value.code is ErrorCode.PAPER_INSUFFICIENT_EQUITY
    after = service.get(order.order_id, account_id="paper")
    assert after is not None and after.status == "rejected" and after.reserved == "0"
    account = env.accounts.get_account("paper")
    assert account is not None and account.wallet_balance == "10000" and account.order_margin == "0"
    assert env.accounts.positions("paper") == ()
