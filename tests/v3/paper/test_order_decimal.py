"""低全局精度不得改变明确张数、预留释放或派生现金。"""

from decimal import Decimal, localcontext
from uuid import uuid4

from packages.core_v3.paper.order_models import ConfirmPaperOrder

from .test_order_fills import next_bar, services
from .test_order_support import OrderEnvironment


def test_confirmation_fill_and_cancel_ignore_callers_decimal_precision(
    order_environment: OrderEnvironment,
) -> None:
    env = order_environment
    service, executor = services(env)
    with localcontext() as context:
        context.prec = 2
        order = service.confirm(
            ConfirmPaperOrder.model_validate(env.command(requested_contracts="1.23"))
        )
        observation, opened = next_bar(env, "110")
        result = executor.apply(
            executor.observe(
                order.order_id, account_id="paper", bar_observation_id=observation, open_at=opened
            )
        )
    assert result.fill is not None and result.fill.quantity_base == "0.0123"
    account = env.accounts.get_account("paper")
    assert (
        account is not None
        and account.wallet_balance == "9999.9993235"
        and account.order_margin == "0"
    )
    position_id = result.order.frozen.position_id
    env.reference_id = observation
    with localcontext() as context:
        context.prec = 2
        another = service.confirm(
            ConfirmPaperOrder.model_validate(
                env.command(
                    requested_contracts="1.23", mark_observation_ids={position_id: observation}
                )
            )
        )
        service.cancel(another.order_id, account_id="paper", command_id=str(uuid4()))
    after = env.accounts.get_account("paper")
    assert after is not None and after.order_margin == "0"
    assert Decimal(after.wallet_balance) == Decimal("9999.9993235")
