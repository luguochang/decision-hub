"""读取时点与纯估值边界都不能接纳以后的现金版本。"""

from datetime import timedelta

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.paper.valuation import value_account

from .test_order_fills import next_bar, services
from .test_order_support import OrderEnvironment


def test_latest_cash_state_cannot_be_relabelled_as_an_earlier_valuation(
    order_environment: OrderEnvironment,
) -> None:
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service, executor = services(env)
    order = service.confirm(ConfirmPaperOrder.model_validate(env.command()))
    before_fill = env.clock
    observation, opened = next_bar(env, "110")
    executor.apply(
        executor.observe(
            order.order_id, account_id="paper", bar_observation_id=observation, open_at=opened
        )
    )
    latest = env.accounts.get_account("paper")
    assert latest is not None
    with pytest.raises(CoreError):
        value_account(latest, (), {}, as_of=before_fill)
    old = env.accounts.value_account("paper", {}, as_of=before_fill - timedelta(microseconds=1))
    assert old.wallet_balance == "10000" and old.order_margin == "0"
