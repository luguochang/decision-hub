"""取消释放同单预留，历史快照不能看见以后提交的现金或保留金额。"""

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from .test_order_support import OrderEnvironment


def test_cancel_is_idempotent_and_historical_account_keeps_its_own_prefix(
    order_environment: OrderEnvironment,
) -> None:
    from packages.core_v3.paper.order import OrderService
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service = OrderService(
        env.accounts, artifacts=env.artifacts, reports=env.reports, clock=env.now
    )
    command = ConfirmPaperOrder.model_validate(env.command())
    opened = service.confirm(command)
    confirmation = env.clock
    env.clock += timedelta(seconds=10)
    cancel_id = str(uuid4())
    cancelled = service.cancel(opened.order_id, account_id="paper", command_id=cancel_id)
    assert cancelled.status == "cancelled" and cancelled.reserved == "0"
    assert service.cancel(opened.order_id, account_id="paper", command_id=cancel_id) == cancelled
    current = env.accounts.get_account("paper")
    before = env.accounts.get_account("paper", as_of=confirmation - timedelta(microseconds=1))
    reserved = env.accounts.get_account("paper", as_of=confirmation)
    assert current is not None and before is not None and reserved is not None
    assert current.wallet_balance == before.wallet_balance == reserved.wallet_balance == "10000"
    assert current.order_margin == before.order_margin == "0"
    assert Decimal(reserved.order_margin) == Decimal("1.0005")
    assert len(env.accounts.ledger("paper")) == 3
