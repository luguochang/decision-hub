"""Q021 候选方向保持原算法，双方核验完成前均未激活。"""

from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.forecast.aggregator import aggregate_views
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.forecast.plan_policy import PlanVersion
from packages.core_v3.forecast.planner import build_plan
from packages.core_v3.horizons import Horizon

from .test_long_window_support import long_case
from .test_plan_support import plan_case


@pytest.mark.parametrize("horizon", ["4h", "24h", "72h"])
async def test_v4_all_horizons_keep_unactivated_both_sides_and_same_economic_values(
    db_path: Path, horizon: Horizon
) -> None:
    values = await (plan_case(db_path) if horizon == "4h" else long_case(db_path, horizon))
    old = build_plan(*values, schema_version=2 if horizon == "4h" else 3)
    plan = build_plan(*values, schema_version=cast(PlanVersion, 4))
    activation = plan.activation
    assert activation is not None
    assert activation.state == "unactivated" and activation.execution_authorized is False
    assert plan.selected_side == old.selected_side and plan.forecast == old.forecast
    assert (plan.long, plan.short, plan.funding, plan.costs) == (
        old.long,
        old.short,
        old.funding,
        old.costs,
    )
    assert activation.selected_candidate == plan.selected_side
    assert {item.side for item in activation.sides} == {"long", "short"}
    for item in activation.sides:
        assert item.state == "unactivated" and item.price_trigger_authorizes is False
        assert item.continue_watch and item.release_requirements
        assert all(x.status == "unverified" for x in item.release_requirements)
    assert PlanBundle.model_validate_json(plan.model_dump_json()) == plan


@pytest.mark.parametrize("vector", [(0.8, 0.1, 0.1), (0.1, 0.8, 0.1), (0.1, 0.1, 0.8)])
async def test_selected_and_watch_all_expose_execution_recheck_requirements(
    db_path: Path, vector: tuple[float, float, float]
) -> None:
    values = await plan_case(db_path, vector=vector)
    plan = build_plan(*values, schema_version=cast(PlanVersion, 4))
    value = plan.model_dump(mode="json")["activation"]
    requirements = {x["id"]: x["description"] for x in value["recheck_requirements"]}
    assert {
        "actual_entry_price_time",
        "actual_exit_clock",
        "quantity_margin_parameters",
        "actual_fees",
        "actual_funding",
        "execution_costs",
    } <= set(requirements)
    assert "入场价" in requirements["actual_entry_price_time"]
    assert "实际结算" in requirements["actual_funding"]
    assert "零" in requirements["execution_costs"]
    audit = value["selection_audit"]
    assert audit["calibrated"] is False and audit["historical_point_in_time"] is False
    assert audit["view_independence"] == "not_established"
    assert "不证明" in audit["interpretation"]
    assert "期望收益" in audit["interpretation"]
    assert (
        plan.expected_value is plan.stop_hit_probability is plan.take_profit_hit_probability is None
    )


async def test_shared_evidence_uses_real_three_way_intersection_and_ties_remain_watch(
    db_path: Path,
) -> None:
    inputs, aggregate, costs = await plan_case(db_path, vector=(0.5, 0.5, 0.0))
    source_ids = [item.source_id for item in inputs.evidence.items]
    assert len(source_ids) >= 4
    subsets = (
        (source_ids[0], source_ids[1]),
        (source_ids[1], source_ids[2]),
        (source_ids[1], source_ids[3]),
    )
    views = [
        view.model_copy(update={"evidence_source_ids": subset})
        for view, subset in zip(aggregate.views, subsets, strict=True)
    ]
    plan = build_plan(inputs, aggregate_views(inputs, views), costs, schema_version=4)
    assert plan.activation is not None
    audit = plan.activation.selection_audit
    assert set(audit.directional_leaders) == {"up", "down"}
    assert audit.shared_evidence_source_ids == (source_ids[1],)
    assert plan.selected_side == "watch" and audit.target_net_return is None
