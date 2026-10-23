"""政策和纯候选的严格边界不能被复制模型或时间回退绕过。"""

from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError
from packages.core_v3.paper.execution_models import BarDecision
from packages.core_v3.paper.execution_policy import evaluate_bar, validate_policy

from .test_execution_support import AT, bar, order, policy


@pytest.mark.parametrize(
    "price,effective,triggered", [(None, AT, None), ("100", None, None), ("100", AT, AT)]
)
def test_a_fill_candidate_cannot_omit_its_price_clock_or_also_be_a_trigger(
    price: str | None,
    effective: datetime | None,
    triggered: datetime | None,
) -> None:
    with pytest.raises(ValidationError):
        BarDecision(
            action="fill",
            price=price,
            quantity_contracts="1",
            effective_at=effective,
            triggered_at=triggered,
            reason="synthetic",
            bar_observation_id="b" * 64,
            policy_sha256="a" * 64,
        )


def test_original_verification_requirement_cannot_be_a_numeric_boolean() -> None:
    result = evaluate_bar(order(), bar(), policy(), as_of=AT + timedelta(minutes=1))
    raw = result.model_dump(mode="python")
    raw["apply_requires_original_verification"] = 1
    with pytest.raises(ValidationError):
        BarDecision.model_validate(raw)


@pytest.mark.parametrize("kind", ["leverage", "future", "fee", "numeric_version"])
def test_first_version_policy_rejects_future_fees_or_extra_leverage(kind: str) -> None:
    value = policy()
    if kind == "leverage":
        value = value.model_copy(update={"leverage": "3"})
    elif kind == "future":
        value = value.model_copy(update={"configured_at": AT + timedelta(seconds=1)})
    elif kind == "fee":
        value = value.model_copy(
            update={"fee_policy": value.fee_policy.model_copy(update={"taker_entry_rate": "NaN"})}
        )
    else:
        value = value.model_copy(update={"schema_version": True})
    with pytest.raises(ValueError):
        validate_policy(value, confirmed_at=AT, leverage="1")
    with pytest.raises(ValueError):
        validate_policy(policy(), confirmed_at=AT, leverage="3")


def test_partial_activation_interval_and_early_confirm_are_not_eligible() -> None:
    terms = order(activation_at=AT + timedelta(seconds=30))
    assert evaluate_bar(terms, bar(), policy(), as_of=AT + timedelta(minutes=1)).action == "wait"
    with pytest.raises(ValueError):
        bar(known=AT + timedelta(seconds=59))
    damaged = bar().model_copy(update={"known_at": AT + timedelta(seconds=59)})
    with pytest.raises(ValueError):
        evaluate_bar(order(), damaged, policy(), as_of=AT + timedelta(minutes=1))
    assert (
        evaluate_bar(
            terms, bar(opened=AT + timedelta(minutes=1)), policy(), as_of=AT + timedelta(minutes=2)
        ).price
        == "105"
    )


def test_unhit_limit_advances_only_an_explicit_previous_bar_cursor() -> None:
    terms = order(kind="limit", limit_price="80")
    assert evaluate_bar(terms, bar(), policy(), as_of=AT + timedelta(minutes=1)).action == "wait"
    next_bar = bar(opened=AT + timedelta(minutes=1), prices=("85", "90", "75", "88"))
    with pytest.raises(CoreError):
        evaluate_bar(terms, next_bar, policy(), as_of=AT + timedelta(minutes=2))
    progressed = terms.model_copy(update={"cursor_close_at": AT + timedelta(minutes=1)})
    assert (
        evaluate_bar(progressed, next_bar, policy(), as_of=AT + timedelta(minutes=2)).price == "80"
    )


def test_future_bar_or_exclusive_expiry_cannot_fill() -> None:
    with pytest.raises(CoreError):
        evaluate_bar(order(), bar(), policy(), as_of=AT + timedelta(seconds=59))
    expired = order(expires_at=AT + timedelta(minutes=1))
    result = evaluate_bar(expired, bar(), policy(), as_of=AT + timedelta(minutes=1))
    assert result.action == "wait" and result.reason == "expired_cancel_required"


def test_take_profit_low_threshold_only_triggers_then_waits_for_next_whole_bar() -> None:
    terms = order(
        action="sell", kind="take_profit_market", trigger_price="95", trigger_operator="le"
    )
    trigger = evaluate_bar(terms, bar(), policy(), as_of=AT + timedelta(minutes=1))
    assert trigger.action == "trigger" and trigger.price is None
    activated = terms.model_copy(update={"triggered_at": trigger.triggered_at})
    following = bar(opened=AT + timedelta(minutes=1), prices=("98", "99", "90", "92"))
    filled = evaluate_bar(activated, following, policy(), as_of=AT + timedelta(minutes=2))
    assert filled.price == "92" and filled.reason == "first_complete_bar_close"
