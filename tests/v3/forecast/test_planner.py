"""纯 PLAN 不调用模型，不将方向概率当作触价概率或收益期望。"""

from datetime import timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.plan_cost_models import PlanCostInputs
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.forecast.planner import build_plan

from .test_plan_support import plan_case


async def test_both_sides_keep_real_reference_cost_sources_and_hand_checked_scenarios(
    db_path: Path,
) -> None:
    inputs, aggregate, costs = await plan_case(db_path)
    plan = build_plan(inputs, aggregate, costs)
    assert plan.selected_side == "long" and plan.watch_reasons == ()
    assert plan.reference_price == inputs.reference_price
    assert (
        plan.reference_at == inputs.reference_at
        and plan.reference_known_at == inputs.reference_known_at
    )
    assert plan.forecast == aggregate and plan.costs == costs
    assert plan.forecast_sha256 == digest(aggregate.model_dump(mode="json"))
    assert plan.cost_inputs_sha256 == costs.manifest_sha256
    assert plan.inputs_sha256 == digest(inputs.input_manifest)
    assert plan.long.target_scenario is not None and plan.long.stop_scenario is not None
    assert plan.short.target_scenario is not None and plan.short.stop_scenario is not None
    assert plan.long.target_scenario.gross_return == "0.05"
    assert plan.long.target_scenario.taker_cost == "0.001025"
    assert plan.long.target_scenario.net_return == "0.047975"
    assert plan.long.stop_scenario.net_return == "-0.02199"
    assert plan.short.target_scenario.net_return == "0.050025"
    assert plan.short.stop_scenario.net_return == "-0.02001"
    assert plan.long.target_scenario.holding_until == plan.target_end
    assert plan.funding.settlement_count == 1 and plan.funding.projected_time_count == 0
    assert plan.costs.policy.label == "PAPER成本政策，非账户实测费率"
    assert (
        plan.expected_value is plan.stop_hit_probability is plan.take_profit_hit_probability is None
    )
    assert PlanBundle.model_validate_json(plan.model_dump_json()) == plan


async def test_triggers_and_invalidation_use_explicit_prices_and_expiry_clock(
    db_path: Path,
) -> None:
    inputs, aggregate, costs = await plan_case(db_path)
    plan = build_plan(inputs, aggregate, costs)
    for side in (plan.long, plan.short):
        assert side.trigger is not None and side.invalidation is not None
        assert (
            side.trigger.valid_from == inputs.as_of and side.trigger.expires_at == inputs.target_end
        )
        assert side.invalidation.expires_at == inputs.target_end
        assert side.invalidation.unentered_expiry == "cancel"
        assert side.invalidation.entered_expiry == "exit"
    assert plan.long.trigger is not None and plan.short.trigger is not None
    assert (plan.long.trigger.lower_price, plan.long.trigger.lower_inclusive) == (
        plan.long.stop_price,
        False,
    )
    assert (plan.long.trigger.upper_price, plan.long.trigger.upper_inclusive) == (
        plan.reference_price,
        True,
    )
    assert (plan.short.trigger.lower_price, plan.short.trigger.lower_inclusive) == (
        plan.reference_price,
        True,
    )
    assert (plan.short.trigger.upper_price, plan.short.trigger.upper_inclusive) == (
        plan.short.stop_price,
        False,
    )
    assert plan.long.invalidation is not None and plan.short.invalidation is not None
    assert (
        plan.long.invalidation.stop_operator == "le"
        and plan.short.invalidation.stop_operator == "ge"
    )


@pytest.mark.parametrize(
    "vector,selected,reason",
    [
        ((0.1, 0.8, 0.1), "short", None),
        ((0.1, 0.1, 0.8), "watch", "neutral_or_tied_direction"),
        ((0.5, 0.5, 0.0), "watch", "neutral_or_tied_direction"),
    ],
)
async def test_only_unique_direction_advantage_selects_a_side(
    db_path: Path,
    vector: tuple[float, float, float],
    selected: str,
    reason: str | None,
) -> None:
    inputs, aggregate, costs = await plan_case(db_path, vector=vector)
    plan = build_plan(inputs, aggregate, costs)
    assert plan.selected_side == selected
    assert plan.watch_reasons == (() if reason is None else (reason,))
    assert bool(plan.release_conditions) == (selected == "watch")


async def test_zero_geometry_is_watch_without_fabricated_floor_and_has_release_condition(
    db_path: Path,
) -> None:
    inputs, aggregate, costs = await plan_case(db_path, stop_ratio="0", target_ratio="0")
    plan = build_plan(inputs, aggregate, costs)
    assert plan.selected_side == "watch" and "invalid_price_geometry" in plan.watch_reasons
    for side in (plan.long, plan.short):
        assert (
            Decimal(side.stop_price)
            == Decimal(side.target_price)
            == Decimal(inputs.reference_price)
        )
        assert not side.geometry_valid and side.target_scenario is side.stop_scenario is None
        assert side.trigger is side.invalidation is None
    assert "重新研究并获得严格正的有效止损止盈价距" in plan.release_conditions


async def test_nonpositive_selected_net_target_is_watch_not_claimed_positive_ev(
    db_path: Path,
) -> None:
    inputs, aggregate, costs = await plan_case(db_path, fee="0.1")
    plan = build_plan(inputs, aggregate, costs)
    assert plan.selected_side == "watch" and plan.watch_reasons == ("nonpositive_net_target",)
    assert "重新研究并使所选侧含成本目标情景净值转正" in plan.release_conditions
    assert plan.expected_value is None


async def test_known_zero_settlements_keeps_quote_instead_of_zeroing_unknown_cost(
    db_path: Path,
) -> None:
    inputs, aggregate, costs = await plan_case(db_path, first_hours=5)
    plan = build_plan(inputs, aggregate, costs)
    assert plan.funding.settlement_count == 0 and plan.funding.first_settlement is None
    assert plan.long.target_scenario is not None
    assert plan.long.target_scenario.signed_funding_estimate == "0"
    assert plan.long.target_scenario.net_return == "0.048975"
    with pytest.raises(CoreError) as caught:
        build_plan(inputs, aggregate, cast(PlanCostInputs, None))
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND


@pytest.mark.parametrize("kind", ["cost_run", "cost_asof", "cost_future", "forecast", "inputs"])
async def test_foreign_or_stale_input_binding_is_rejected(db_path: Path, kind: str) -> None:
    inputs, aggregate, costs = await plan_case(db_path)
    if kind == "cost_run":
        costs = costs.model_copy(update={"run_id": "other"})
    elif kind == "cost_asof":
        costs = costs.model_copy(update={"as_of": costs.as_of + timedelta(seconds=1)})
    elif kind == "cost_future":
        costs = costs.model_copy(
            update={"policy": costs.policy.model_copy(update={"configured_at": inputs.as_of})}
        )
    elif kind == "forecast":
        aggregate = aggregate.model_copy(update={"reference_price": "1"})
    else:
        inputs = inputs.model_copy(
            update={"input_manifest": {**inputs.input_manifest, "stale": True}}
        )
    with pytest.raises(CoreError):
        build_plan(inputs, aggregate, costs)


async def test_plan_calculation_and_reopen_ignore_external_decimal_context(db_path: Path) -> None:
    inputs, aggregate, costs = await plan_case(db_path)
    expected = build_plan(inputs, aggregate, costs)
    with localcontext() as context:
        context.prec = 2
        result = build_plan(inputs, aggregate, costs)
        reopened = PlanBundle.model_validate_json(result.model_dump_json())
    assert result == reopened == expected
