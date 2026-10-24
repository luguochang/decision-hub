"""真实临时SQLite与原生发布门禁；所有订单和市场材料明确合成。"""

from decimal import Decimal

from .test_order_support import OrderEnvironment
from .test_order_support import order_environment as order_environment


async def test_confirm_reserves_margin_and_fee_without_charging_or_opening(
    order_environment: OrderEnvironment,
) -> None:
    from packages.core_v3.paper.order import OrderService
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service = OrderService(
        env.accounts, artifacts=env.artifacts, reports=env.reports, clock=env.now
    )
    command = ConfirmPaperOrder.model_validate(env.command())
    result = service.confirm(command)
    account = env.accounts.get_account("paper")
    assert account is not None
    assert result.status == "queued" and Decimal(result.reserved) == Decimal("1.0005")
    assert account.wallet_balance == "10000" and Decimal(account.order_margin) == Decimal("1.0005")
    assert env.accounts.positions("paper") == ()
    assert service.confirm(command) == result
    assert len(env.accounts.ledger("paper")) == 2
