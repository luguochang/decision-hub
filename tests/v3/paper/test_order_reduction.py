"""逐lot部分减仓；现金PnL和退出费立即入账，不等待事后结算。"""

from datetime import timedelta
from decimal import Decimal

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.paper.execution import OrderExecutor
from packages.core_v3.paper.fill_records import ExecutionResult
from packages.core_v3.paper.order import OrderService

from .test_order_fills import next_bar, services
from .test_order_support import OrderEnvironment, put_bar


def test_resting_limit_margin_and_fee_use_the_policy_fill_price_not_bar_close(
    order_environment: OrderEnvironment,
) -> None:
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service, executor = services(env)
    order = service.confirm(
        ConfirmPaperOrder.model_validate(env.command(kind="limit", limit_price="100"))
    )
    opened = env.clock.replace(second=0, microsecond=0) + timedelta(minutes=1)
    observation = put_bar(env, opened, prices=("95", "110", "90", "110"))
    env.clock = opened + timedelta(minutes=1, seconds=2)
    result = executor.apply(
        executor.observe(
            order.order_id, account_id="paper", bar_observation_id=observation, open_at=opened
        )
    )
    assert result.fill is not None and result.fill.price == "95" and result.fill.fee == "0.000475"
    position = env.accounts.positions("paper")[0]
    assert Decimal(position.initial_margin) == Decimal("0.95") and position.entry_price == "95"


def _reduce_once(
    env: OrderEnvironment,
    service: OrderService,
    executor: OrderExecutor,
    position_id: str,
    reference: str,
    price: str,
) -> tuple[ExecutionResult, str]:
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env.reference_id = reference
    command = ConfirmPaperOrder.model_validate(
        env.command(
            reduce_only=True,
            position_id=position_id,
            requested_contracts="0.5",
            mark_observation_ids={position_id: reference},
        )
    )
    order = service.confirm(command)
    observation, opened = next_bar(env, price)
    result = executor.apply(
        executor.observe(
            order.order_id,
            account_id="paper",
            bar_observation_id=observation,
            open_at=opened,
            mark_observation_ids={position_id: observation},
        )
    )
    return result, observation


def test_partial_then_full_reduce_uses_remaining_lot_cost_and_never_double_charges_entry_fee(
    order_environment: OrderEnvironment,
) -> None:
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service, executor = services(env)
    entry = service.confirm(ConfirmPaperOrder.model_validate(env.command()))
    observed, opened = next_bar(env, "110")
    filled = executor.apply(
        executor.observe(
            entry.order_id, account_id="paper", bar_observation_id=observed, open_at=opened
        )
    )
    position_id = filled.order.frozen.position_id
    partial, current = _reduce_once(env, service, executor, position_id, observed, "120")
    assert (
        partial.fill is not None
        and partial.fill.realized_pnl == "0.05"
        and partial.fill.fee == "0.0003"
    )
    position = env.accounts.positions("paper")[0]
    assert position.quantity_base == "0.005" and position.quote_cost_basis == "0.55"
    account = env.accounts.get_account("paper")
    assert account is not None and account.wallet_balance == "10000.04915"
    final, _ = _reduce_once(env, service, executor, position_id, current, "90")
    assert final.fill is not None and final.fill.realized_pnl == "-0.1"
    assert env.accounts.positions("paper") == ()
    closed = env.accounts.get_position("paper", position_id)
    assert closed.status == "closed" and closed.quote_cost_basis == "0"
    assert closed.realized_pnl == "-0.05" and closed.fees_paid == "0.001075"
    account = env.accounts.get_account("paper")
    assert account is not None and account.wallet_balance == "9999.948925"


def test_even_a_rehashed_price_candidate_cannot_substitute_for_original_policy_result(
    order_environment: OrderEnvironment,
) -> None:
    from packages.core_v3.paper.models import digest
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service, executor = services(env)
    order = service.confirm(ConfirmPaperOrder.model_validate(env.command()))
    observation, opened = next_bar(env, "110")
    candidate = executor.observe(
        order.order_id, account_id="paper", bar_observation_id=observation, open_at=opened
    )
    bad = candidate.model_copy(
        update={"decision": candidate.decision.model_copy(update={"price": "1"})}
    )
    bad = bad.model_copy(
        update={"candidate_id": digest(bad.model_dump(mode="json", exclude={"candidate_id"}))}
    )
    with pytest.raises(CoreError):
        executor.apply(bad)
    assert env.accounts.positions("paper") == ()
