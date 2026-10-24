"""触发不在原bar成交，双触仅按保守PAPER政策仲裁。"""

from datetime import timedelta

from packages.core_v3.paper.execution import OrderExecutor
from packages.core_v3.paper.order import OrderService
from packages.core_v3.paper.order_models import PaperOrder

from .test_order_fills import next_bar, services
from .test_order_support import OrderEnvironment, put_bar


def test_conditional_order_triggers_then_waits_for_next_whole_receipt_bar(
    order_environment: OrderEnvironment,
) -> None:
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    env = order_environment
    service, executor = services(env)
    order = service.confirm(
        ConfirmPaperOrder.model_validate(
            env.command(kind="stop_market", trigger_price="105", trigger_operator="ge")
        )
    )
    observation, opened = next_bar(env, "110")
    trigger = executor.observe(
        order.order_id, account_id="paper", bar_observation_id=observation, open_at=opened
    )
    result = executor.apply(trigger)
    assert (
        result.action == "trigger" and result.fill is None and env.accounts.positions("paper") == ()
    )
    assert result.order.event.state.triggered_at == env.clock
    observation, opened = next_bar(env, "120")
    completed = executor.apply(
        executor.observe(
            order.order_id, account_id="paper", bar_observation_id=observation, open_at=opened
        )
    )
    assert completed.fill is not None and completed.fill.price == "120"
    assert executor.apply(trigger) == result


def _protection_orders(
    env: OrderEnvironment,
) -> tuple[OrderService, OrderExecutor, PaperOrder, PaperOrder, str]:
    from packages.core_v3.paper.order_models import ConfirmPaperOrder

    service, executor = services(env)
    entry = service.confirm(ConfirmPaperOrder.model_validate(env.command()))
    reference, opened = next_bar(env, "110")
    fill = executor.apply(
        executor.observe(
            entry.order_id, account_id="paper", bar_observation_id=reference, open_at=opened
        )
    )
    position_id = fill.order.frozen.position_id
    env.reference_id = reference
    common = {
        "reduce_only": True,
        "position_id": position_id,
        "oco_group_id": "synthetic:oco",
        "mark_observation_ids": {position_id: reference},
    }
    stop = service.confirm(
        ConfirmPaperOrder.model_validate(
            env.command(**common, kind="stop_market", trigger_price="100", trigger_operator="le")
        )
    )
    target = service.confirm(
        ConfirmPaperOrder.model_validate(
            env.command(
                **common, kind="take_profit_market", trigger_price="120", trigger_operator="ge"
            )
        )
    )
    return service, executor, stop, target, position_id


def test_take_profit_processed_first_still_yields_to_stop_for_same_ambiguous_bar(
    order_environment: OrderEnvironment,
) -> None:

    env = order_environment
    service, executor, stop, target, position_id = _protection_orders(env)
    opened = env.clock.replace(second=0, microsecond=0) + timedelta(minutes=1)
    original = put_bar(env, opened, prices=("110", "125", "95", "110"))
    env.clock = opened + timedelta(minutes=1, seconds=2)
    first = executor.apply(
        executor.observe(
            target.order_id,
            account_id="paper",
            bar_observation_id=original,
            open_at=opened,
            mark_observation_ids={position_id: original},
        )
    )
    assert first.action == "wait" and first.fill is None
    selected = executor.apply(
        executor.observe(
            stop.order_id,
            account_id="paper",
            bar_observation_id=original,
            open_at=opened,
            mark_observation_ids={position_id: original},
        )
    )
    assert selected.action == "trigger" and selected.fill is None
    sibling = service.get(target.order_id, account_id="paper")
    assert sibling is not None and sibling.status == "cancelled" and sibling.reserved == "0"
    next_original, next_open = next_bar(env, "90")
    exited = executor.apply(
        executor.observe(
            stop.order_id,
            account_id="paper",
            bar_observation_id=next_original,
            open_at=next_open,
            mark_observation_ids={position_id: next_original},
        )
    )
    assert (
        exited.fill is not None
        and exited.fill.price == "90"
        and env.accounts.positions("paper") == ()
    )
    assert "ambiguous" in selected.order.event.reason
