"""OHLC只给保守纸政策候选，不冒充bar内部真实路径或交易所成交。"""

from datetime import timedelta

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper.execution_policy import evaluate_bar, protective_candidates

from .test_execution_support import AT, bar, order, policy


def test_market_uses_first_complete_bar_close_and_cannot_skip_to_a_better_bar() -> None:
    decision = evaluate_bar(order(), bar(), policy(), as_of=AT + timedelta(minutes=1))
    assert decision.action == "fill" and decision.price == "105"
    assert decision.effective_at == AT + timedelta(minutes=1)
    with pytest.raises(CoreError) as caught:
        evaluate_bar(
            order(),
            bar(opened=AT + timedelta(minutes=1)),
            policy(),
            as_of=AT + timedelta(minutes=2),
        )
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND


@pytest.mark.parametrize(
    "action,limit,prices,expected",
    [
        ("buy", "100", ("95", "98", "90", "97"), "95"),
        ("sell", "100", ("105", "110", "102", "107"), "105"),
        ("buy", "100", ("105", "110", "95", "108"), "100"),
        ("sell", "100", ("95", "105", "90", "92"), "100"),
    ],
)
def test_opposite_limit_paths_use_actual_open_or_inside_range(
    action: str, limit: str, prices: tuple[str, str, str, str], expected: str
) -> None:
    result = evaluate_bar(
        order(action=action, kind="limit", limit_price=limit),
        bar(prices=prices),
        policy(),
        as_of=AT + timedelta(minutes=1),
    )
    assert result.action == "fill" and result.price == expected


def test_stop_is_only_a_trigger_and_uses_next_complete_bar_after_receipt() -> None:
    terms = order(kind="stop_market", trigger_price="109", trigger_operator="ge")
    result = evaluate_bar(
        terms, bar(known=AT + timedelta(seconds=90)), policy(), as_of=AT + timedelta(seconds=90)
    )
    assert result.action == "trigger" and result.price is None
    assert result.triggered_at == AT + timedelta(seconds=90)
    activated = order(
        kind="stop_market",
        trigger_price="109",
        trigger_operator="ge",
        triggered_at=result.triggered_at,
    )
    crossed = bar(opened=AT + timedelta(minutes=1))
    assert (
        evaluate_bar(activated, crossed, policy(), as_of=AT + timedelta(minutes=2)).action == "wait"
    )
    following = bar(opened=AT + timedelta(minutes=2), prices=("120", "130", "110", "125"))
    filled = evaluate_bar(activated, following, policy(), as_of=AT + timedelta(minutes=3))
    assert filled.action == "fill" and filled.price == "125"


@pytest.mark.parametrize("side", ["long", "short"])
def test_dual_touch_oco_reports_stop_first_ambiguity_without_a_fake_intra_bar_fill(
    side: str,
) -> None:
    stop, target = ("95", "105") if side == "long" else ("105", "95")
    result = protective_candidates(side=side, stop_price=stop, take_profit_price=target, bar=bar())
    assert result.choice == "stop" and result.ambiguous
    assert result.policy == "stop_first_unordered_ohlc"
