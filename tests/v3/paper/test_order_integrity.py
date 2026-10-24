"""原件与命令冲突必须在同一资金事实写入前失败。"""

from uuid import uuid4

import pytest

from packages.core_v3.errors import CoreError

from .test_order_fills import next_bar, services
from .test_order_support import OrderEnvironment


def test_missing_confirmation_original_cannot_be_ignored_at_fill_commit(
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
    reference = env.artifacts.get_observation(env.reference_id)
    assert reference is not None
    path = env.artifacts.directory / reference.content_sha256
    path.rename(path.with_suffix(".unavailable"))
    with pytest.raises(CoreError):
        executor.apply(candidate)
    assert env.accounts.positions("paper") == ()


def test_confirmation_command_cannot_reuse_the_account_creation_operation(
    order_environment: OrderEnvironment,
) -> None:
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service, _ = services(env)
    account_id, operation_id = "another-paper", str(uuid4())
    env.accounts.create_account(account_id, command_id=operation_id)
    command = ConfirmPaperOrder.model_validate(
        env.command(account_id=account_id, command_id=operation_id)
    )
    with pytest.raises(CoreError):
        service.confirm(command)
    assert service.get(command.order_id, account_id=account_id) is None


def test_clock_rollback_cannot_insert_a_new_order_before_the_latest_account_entry(
    order_environment: OrderEnvironment,
) -> None:
    from datetime import timedelta

    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service, _ = services(env)
    service.confirm(ConfirmPaperOrder.model_validate(env.command()))
    env.clock -= timedelta(microseconds=1)
    command = ConfirmPaperOrder.model_validate(env.command())
    with pytest.raises(CoreError):
        service.confirm(command)
    assert len(env.accounts.ledger("paper")) == 2


@pytest.mark.parametrize("damage", ["future_ledger", "changed_quantity"])
def test_reader_rejects_self_consistent_hashes_with_false_command_or_ledger_binding(
    order_environment: OrderEnvironment,
    damage: str,
) -> None:
    import sqlite3

    from packages.core_v3.paper import order_storage
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service, _ = services(env)
    order = service.confirm(ConfirmPaperOrder.model_validate(env.command()))
    updates: dict[str, object] = {"version": 2}
    if damage == "changed_quantity":
        updates.update({"requested_contracts": "2", "remaining_contracts": "2"})
    with sqlite3.connect(env.accounts.db_path) as db:
        db.execute("DROP TRIGGER paper_order_events_ledger_owner")
        order_storage.append_event(
            db,
            frozen=order.frozen,
            state=order.event.state.model_copy(update=updates),
            operation_id="synthetic:bad-binding",
            kind="observed",
            recorded_at=env.clock,
            ledger_sequence=999 if damage == "future_ledger" else order.event.ledger_sequence,
            reason="synthetic",
        )
    with pytest.raises(CoreError):
        service.get(order.order_id, account_id="paper")
