"""用户许可、公开计划、命令归属和资金竞争不能由调用者替换。"""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode

from .test_order_support import OrderEnvironment


@pytest.mark.parametrize(
    "changed", [{"report_id": "missing"}, {"side": "short"}, {"plan_sha256": "0" * 64}]
)
def test_bad_public_plan_does_not_create_order_or_reserve(
    order_environment: OrderEnvironment, changed: dict[str, object]
) -> None:
    from packages.core_v3.paper.order import OrderService
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service = OrderService(
        env.accounts, artifacts=env.artifacts, reports=env.reports, clock=env.now
    )
    command = ConfirmPaperOrder.model_validate(env.command(**changed))
    with pytest.raises(CoreError):
        service.confirm(command)
    assert service.get(command.order_id, account_id="paper") is None
    assert len(env.accounts.ledger("paper")) == 1


@pytest.mark.parametrize("consent", [False, 1, "true"])
def test_paper_confirmation_is_separate_exact_user_consent(
    order_environment: OrderEnvironment, consent: object
) -> None:
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    with pytest.raises(ValidationError):
        ConfirmPaperOrder.model_validate(order_environment.command(paper_confirmed=consent))


def test_order_uuid_cannot_be_reused_for_another_size_or_account(
    order_environment: OrderEnvironment,
) -> None:
    from packages.core_v3.paper.order import OrderService
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service = OrderService(
        env.accounts, artifacts=env.artifacts, reports=env.reports, clock=env.now
    )
    command = ConfirmPaperOrder.model_validate(env.command())
    original = service.confirm(command)
    with pytest.raises(CoreError):
        service.confirm(command.model_copy(update={"requested_contracts": "2"}))
    with pytest.raises(CoreError):
        service.get(original.order_id, account_id="foreign")
    assert service.get(original.order_id, account_id="paper") == original


def test_concurrent_reservations_cannot_both_spend_the_same_equity(
    order_environment: OrderEnvironment,
) -> None:
    from packages.core_v3.paper.order import OrderService
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service = OrderService(
        env.accounts, artifacts=env.artifacts, reports=env.reports, clock=env.now
    )
    commands = [
        ConfirmPaperOrder.model_validate(env.command(requested_contracts="6000")) for _ in range(2)
    ]

    def confirm(index: int) -> object:
        try:
            return service.confirm(commands[index])
        except CoreError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(confirm, range(2)))
    assert results.count(ErrorCode.PAPER_INSUFFICIENT_EQUITY) == 1
    account = env.accounts.get_account("paper")
    assert account is not None and Decimal(account.order_margin) == Decimal("6003")
    assert len(env.accounts.ledger("paper")) == 2
