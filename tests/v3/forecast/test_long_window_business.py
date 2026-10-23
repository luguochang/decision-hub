"""各自H目标及分位数只产生PAPER情景，错绑定在模型副作用前拒绝。"""

from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.aggregation_models import ForecastAggregate
from packages.core_v3.forecast.base_rate_models import canonical_bytes
from packages.core_v3.forecast.bindings import FORECAST_ROLES, forecast_materials, forecast_prompt
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.llm_adjuster import LlmAdjuster
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.forecast.plan_policy import plan_requires_audit
from packages.core_v3.forecast.planner import build_plan
from packages.core_v3.horizons import Horizon, horizon_hours
from packages.core_v3.research.state_machine import JsonValue

from .test_llm_adjuster import ProofExecutor
from .test_long_window_support import long_case, long_setup
from .test_plan_support import plan_case


@pytest.mark.parametrize("horizon,count,net", [("24h", 3, "0.045975"), ("72h", 9, "0.039975")])
async def test_explicit_long_v3_keeps_own_quantiles_cost_clock_and_raw_business(
    db_path: Path,
    horizon: Horizon,
    count: int,
    net: str,
) -> None:
    inputs, forecast, costs = await long_case(db_path, horizon)
    plan = build_plan(inputs, forecast, costs, schema_version=3)
    assert plan.schema_version == 3 and plan.selected_side == "long"
    assert plan.target_end == inputs.as_of + timedelta(hours=horizon_hours(horizon))
    assert plan.geometry_label == f"{horizon}绝对终点收益价距工程规则，非首次触达分位"
    assert plan.long.target_scenario is not None and plan.long.stop_scenario is not None
    assert plan.long.target_scenario.gross_return == "0.05"
    assert plan.long.stop_scenario.gross_return == "-0.02"
    assert plan.funding.settlement_count == count
    assert plan.long.target_scenario.net_return == net
    assert plan.long.target_scenario.holding_until == plan.target_end
    assert (
        plan.expected_value is plan.stop_hit_probability is plan.take_profit_hit_probability is None
    )
    assert PlanBundle.model_validate_json(plan.model_dump_json()) == plan
    assert ForecastAggregate.model_validate_json(forecast.model_dump_json()) == forecast
    for key in ("long_window", "long_window_sha256"):
        assert forecast.materials[key] == inputs.input_manifest[key]
    assert f"给出{horizon}方向" in forecast_prompt(forecast_materials(inputs), "宏观视角")
    assert [view.view_key for view in forecast.views] == [key for key, _ in FORECAST_ROLES]
    assert len({view.session_id for view in forecast.views}) == 3


@pytest.mark.parametrize("damage", ["missing", "sha", "run", "window", "weekend", "nan", "target"])
async def test_wrong_context_is_rejected_before_executor_and_checkpoint_mutation(
    db_path: Path,
    damage: str,
) -> None:
    context, inputs = long_setup(db_path, "24h")
    manifest = deepcopy(inputs.input_manifest)
    raw = cast(dict[str, JsonValue], manifest["long_window"])
    if damage == "missing":
        manifest.pop("long_window")
    elif damage == "sha":
        manifest["long_window_sha256"] = "0" * 64
    elif damage == "run":
        raw["run_id"] = "foreign-run"
    elif damage == "window":
        raw["hourly_window_start"] = inputs.as_of.isoformat()
    elif damage == "weekend":
        raw["crosses_utc_weekend"] = not raw["crosses_utc_weekend"]
    elif damage == "nan":
        manifest["unexpected"] = float("nan")
    if damage not in ("sha", "missing", "nan"):
        manifest["long_window_sha256"] = digest(raw)
    updates: dict[str, object] = {"input_manifest": manifest}
    if damage == "target":
        updates["target_end"] = inputs.as_of + timedelta(hours=4)
    before = context.run.version
    executor = ProofExecutor()
    with pytest.raises(CoreError):
        await LlmAdjuster(executor).estimate(context, inputs.model_copy(update=updates))
    assert executor.calls == [] and context.run.version == before


async def test_long_context_cannot_be_removed_or_rehashed_in_aggregate_materials(
    db_path: Path,
) -> None:
    _, forecast, _ = await long_case(db_path, "24h")
    for damage in ("missing", "run"):
        raw = forecast.model_dump(mode="json")
        materials = raw["materials"]
        if damage == "missing":
            materials.pop("long_window")
        else:
            materials["long_window"]["run_id"] = "foreign-run"
            materials["long_window_sha256"] = digest(materials["long_window"])
        with pytest.raises(ValidationError):
            ForecastAggregate.model_validate_json(canonical_bytes(raw))


async def test_long_plan_cannot_claim_old_version_or_four_hour_geometry(db_path: Path) -> None:
    inputs, forecast, costs = await long_case(db_path, "24h")
    with pytest.raises(CoreError):
        build_plan(inputs, forecast, costs)
    with pytest.raises(CoreError):
        build_plan(inputs, forecast, costs, schema_version=2)
    plan = build_plan(inputs, forecast, costs, schema_version=3)
    raw = plan.model_dump(mode="python")
    raw["geometry_label"] = "4h绝对终点收益价距工程规则，非首次触达分位"
    with pytest.raises(ValidationError):
        PlanBundle.model_validate(raw)


async def test_four_hour_plan_cannot_be_silently_promoted_to_v3(db_path: Path) -> None:
    inputs, forecast, costs = await plan_case(db_path)
    with pytest.raises(CoreError):
        build_plan(inputs, forecast, costs, schema_version=3)
    assert not plan_requires_audit(1) and plan_requires_audit(2) and plan_requires_audit(3)
    assert Decimal(build_plan(inputs, forecast, costs, schema_version=2).long.entry_price) > 0
