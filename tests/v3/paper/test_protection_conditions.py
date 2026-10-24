"""纯退出候选不能伪装真实授权、持久claim或成交。"""

from datetime import timedelta

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.paper.protection_conditions import evaluate_protection
from packages.core_v3.paper.protection_models import ProtectionDecision

from .test_execution_support import AT, bar
from .test_protection_support import instrument, rules


@pytest.mark.parametrize("side,stop,target", [("long", "95", "105"), ("short", "105", "95")])
def test_both_touches_keep_both_hits_and_stop_first_without_filling(
    side: str, stop: str, target: str
) -> None:
    result = evaluate_protection(
        rules(side=side, stop_price=stop, take_profit_price=target),
        instrument(),
        bar=bar(),
        as_of=AT + timedelta(minutes=1),
        cursor_close_at=None,
    )
    assert result.hits == ("stop", "take_profit")
    assert result.choice == "stop" and result.ambiguous_stop_first
    assert result.action == "exit_candidate"
    assert result.execution_authorized is False
    assert result.requires_original_verification and result.requires_persisted_exit_claim
    assert "fill_price" not in result.model_dump()


def test_all_hits_preserved_and_time_expiry_never_hides_unknown_invalidation() -> None:
    at = AT + timedelta(minutes=1)
    result = evaluate_protection(
        rules(
            held_expires_at=at,
            invalidation_price="96",
            invalidation_operator="le",
            unsupported_invalidations=("DXY above a prose threshold",),
        ),
        instrument(),
        bar=bar(),
        as_of=at,
        cursor_close_at=None,
    )
    assert result.hits == ("stop", "invalidation", "expiry", "take_profit")
    assert result.choice == "stop"
    unknown = [row for row in result.conditions if row.state == "unknown"]
    assert len(unknown) == 1 and unknown[0].reason == "unsupported_invalidation"


def test_expiry_and_typed_time_work_without_price_or_event_facts() -> None:
    at = AT + timedelta(hours=4)
    result = evaluate_protection(
        rules(invalidate_at=at, unsupported_invalidations=("unverified event",)),
        instrument(),
        bar=None,
        as_of=at,
        cursor_close_at=None,
    )
    assert result.hits == ("invalidation", "expiry")
    assert result.choice == "invalidation" and result.action == "exit_candidate"
    assert result.next_cursor_close_at is None
    assert sum(row.state == "unknown" for row in result.conditions) == 3


def test_independent_exit_window_preserves_expiry_but_refuses_an_overdue_candidate() -> None:
    spec = rules()
    result = evaluate_protection(
        spec, instrument(), bar=None, as_of=spec.exit_order_valid_until, cursor_close_at=None
    )
    assert result.hits == ("expiry",) and result.choice == "expiry"
    assert result.action == "overdue"
    with pytest.raises(ValueError):
        rules(exit_order_valid_until=spec.held_expires_at)


def test_activation_bar_excluded_and_first_full_bar_requires_a_contiguous_cursor() -> None:
    spec = rules(activation_at=AT + timedelta(seconds=30))
    before = evaluate_protection(
        spec, instrument(), bar=bar(), as_of=AT + timedelta(minutes=1), cursor_close_at=None
    )
    assert not before.hits and before.next_cursor_close_at is None
    first = bar(opened=AT + timedelta(minutes=1), prices=("100", "104", "96", "101"))
    current = evaluate_protection(
        spec, instrument(), bar=first, as_of=AT + timedelta(minutes=2), cursor_close_at=None
    )
    assert current.action == "wait" and current.next_cursor_close_at == first.close_at
    repeated = evaluate_protection(
        spec, instrument(), bar=first, as_of=first.known_at, cursor_close_at=first.close_at
    )
    assert repeated.action == "wait" and repeated.next_cursor_close_at == first.close_at
    with pytest.raises(CoreError):
        evaluate_protection(
            spec,
            instrument(),
            bar=bar(opened=AT + timedelta(minutes=2)),
            as_of=AT + timedelta(minutes=3),
            cursor_close_at=None,
        )


@pytest.mark.parametrize("field,value", [("stop_price", "95.01"), ("side", "short")])
def test_non_tick_and_wrong_geometry_are_rejected_without_rounding(field: str, value: str) -> None:
    with pytest.raises(ValueError):
        evaluate_protection(
            rules(**{field: value}),
            instrument(),
            bar=bar(),
            as_of=AT + timedelta(minutes=1),
            cursor_close_at=None,
        )


def test_future_bar_unknown_instrument_and_mutated_rules_cannot_enter_pure_boundary() -> None:
    with pytest.raises(CoreError):
        evaluate_protection(rules(), instrument(), bar=bar(), as_of=AT, cursor_close_at=None)
    with pytest.raises(ValueError):
        evaluate_protection(
            rules(instrument_observation_id="f" * 64),
            instrument(),
            bar=None,
            as_of=AT,
            cursor_close_at=None,
        )
    damaged = rules().model_copy(update={"stop_price": "NaN"})
    with pytest.raises(ValueError):
        evaluate_protection(damaged, instrument(), bar=None, as_of=AT, cursor_close_at=None)


@pytest.mark.parametrize("field", ["execution_authorized", "requires_original_verification"])
def test_numeric_permission_flags_are_not_accepted(field: str) -> None:
    result = evaluate_protection(
        rules(), instrument(), bar=bar(), as_of=AT + timedelta(minutes=1), cursor_close_at=None
    )
    with pytest.raises(ValueError):
        ProtectionDecision.model_validate({**result.model_dump(mode="python"), field: 1})


def test_serialized_overdue_candidate_cannot_be_relabelled_actionable() -> None:
    spec = rules()
    result = evaluate_protection(
        spec, instrument(), bar=None, as_of=spec.exit_order_valid_until, cursor_close_at=None
    )
    with pytest.raises(ValueError):
        ProtectionDecision.model_validate(
            {**result.model_dump(mode="python"), "action": "exit_candidate"}
        )


@pytest.mark.parametrize(
    "side,stop,target,prices,choice",
    [
        ("long", "95", "105", ("100", "104", "95", "101"), "stop"),
        ("long", "95", "105", ("100", "105", "96", "101"), "take_profit"),
        ("short", "105", "95", ("100", "105", "96", "101"), "stop"),
        ("short", "105", "95", ("100", "104", "95", "101"), "take_profit"),
    ],
)
def test_single_price_boundary_is_inclusive_in_both_directions(
    side: str, stop: str, target: str, prices: tuple[str, str, str, str], choice: str
) -> None:
    result = evaluate_protection(
        rules(side=side, stop_price=stop, take_profit_price=target),
        instrument(),
        bar=bar(prices=prices),
        as_of=AT + timedelta(minutes=1),
        cursor_close_at=None,
    )
    assert result.choice == choice and result.hits == (choice,)
    assert not result.ambiguous_stop_first


def test_typed_price_invalidation_does_not_require_stop_or_profit_touch() -> None:
    result = evaluate_protection(
        rules(invalidation_price="102", invalidation_operator="ge"),
        instrument(),
        bar=bar(prices=("100", "102", "96", "101")),
        as_of=AT + timedelta(minutes=1),
        cursor_close_at=None,
    )
    assert result.hits == ("invalidation",)
    assert result.choice == "invalidation" and result.action == "exit_candidate"


def test_unknown_alone_does_not_trigger_and_cursor_cannot_claim_future_or_missing_prefix() -> None:
    result = evaluate_protection(
        rules(unsupported_invalidations=("unsupported event",)),
        instrument(),
        bar=None,
        as_of=AT,
        cursor_close_at=None,
    )
    assert result.action == "wait" and not result.hits
    assert [row.state for row in result.conditions] == ["unknown", "unknown", "unknown", "unmet"]
    for cursor in (AT, AT + timedelta(minutes=2), AT + timedelta(seconds=90)):
        with pytest.raises(ValueError):
            evaluate_protection(
                rules(),
                instrument(),
                bar=None,
                as_of=AT + timedelta(minutes=1),
                cursor_close_at=cursor,
            )


def test_explicit_utc_and_matching_condition_fields_are_required() -> None:
    for changes in (
        {"held_expires_at": AT.replace(tzinfo=None)},
        {"invalidation_operator": "ge"},
        {"revision": True},
    ):
        with pytest.raises(ValueError):
            rules(**changes)


@pytest.mark.parametrize("unavailable", ["gap", "future_receipt"])
def test_time_exit_survives_unavailable_price_without_claiming_a_price_observation(
    unavailable: str,
) -> None:
    at = AT + timedelta(hours=4)
    supplied = (
        bar(opened=at - timedelta(minutes=1))
        if unavailable == "gap"
        else bar(known=at + timedelta(seconds=1))
    )
    result = evaluate_protection(
        rules(), instrument(), bar=supplied, as_of=at, cursor_close_at=None
    )
    assert result.hits == ("expiry",) and result.choice == "expiry"
    assert result.action == "exit_candidate" and result.bar_observation_id is None
    assert result.next_cursor_close_at is None and result.execution_authorized is False
    assert all(row.state == "unknown" for row in result.conditions if row.kind != "expiry")
