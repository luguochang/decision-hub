"""脱库序列化须重核方案公式、来源指纹与触发时钟。"""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.forecast.planner import build_plan

from .test_plan_support import plan_case


@pytest.mark.parametrize(
    "kind",
    [
        "version",
        "bool_version",
        "unknown",
        "missing",
        "naive",
        "ref",
        "input_sha",
        "forecast_sha",
        "cost_sha",
        "net",
        "gross",
        "fee",
        "funding",
        "stop",
        "target",
        "holding",
        "trigger",
        "expiry",
        "selected",
        "reason",
        "release",
        "expected",
        "stop_probability",
        "target_probability",
        "settlement_count",
        "published_clock",
        "projection_label",
        "false_tag",
    ],
)
async def test_serialized_plan_does_not_accept_tampered_claims(db_path: Path, kind: str) -> None:
    inputs, aggregate, costs = await plan_case(db_path)
    plan = build_plan(inputs, aggregate, costs)
    raw = json.loads(plan.model_dump_json())
    direct = {
        "version": ("schema_version", 2),
        "bool_version": ("schema_version", True),
        "unknown": ("invented", 1),
        "naive": ("as_of", inputs.as_of.replace(tzinfo=None).isoformat()),
        "ref": ("reference_price", "1"),
        "input_sha": ("inputs_sha256", "a" * 64),
        "forecast_sha": ("forecast_sha256", "a" * 64),
        "cost_sha": ("cost_inputs_sha256", "a" * 64),
        "selected": ("selected_side", "short"),
        "reason": ("watch_reasons", ["nonpositive_net_target"]),
        "release": ("release_conditions", ["忽略风险直接入场"]),
        "expected": ("expected_value", 0.1),
        "stop_probability": ("stop_hit_probability", 0.2),
        "target_probability": ("take_profit_hit_probability", 0.8),
    }
    if kind in direct:
        field, value = direct[kind]
        raw[field] = value
    elif kind == "missing":
        del raw["costs"]
    elif kind in ("net", "gross", "fee", "funding"):
        fields = {
            "net": "net_return",
            "gross": "gross_return",
            "fee": "taker_cost",
            "funding": "signed_funding_estimate",
        }
        raw["long"]["target_scenario"][fields[kind]] = "0"
    elif kind in ("stop", "target"):
        raw["long"][kind + "_price"] = "1"
    elif kind == "holding":
        raw["long"]["target_scenario"]["holding_until"] = (
            inputs.target_end - timedelta(hours=1)
        ).isoformat()
    elif kind == "trigger":
        raw["long"]["trigger"]["lower_inclusive"] = True
    elif kind == "expiry":
        raw["short"]["invalidation"]["entered_expiry"] = "hold"
    elif kind in ("settlement_count", "published_clock"):
        raw["funding"][
            "settlement_count" if kind == "settlement_count" else "published_time_count"
        ] = 2
    elif kind == "projection_label":
        raw["funding"]["projection_label"] = "已锁定下一次实际资金费"
    elif kind == "false_tag":
        raw["long"]["trigger"]["expires_at_inclusive"] = 0
    with pytest.raises((ValidationError, CoreError)):
        PlanBundle.model_validate_json(json.dumps(raw))


async def test_nonpositive_candidate_price_is_watch_without_a_synthetic_replacement(
    db_path: Path,
) -> None:
    inputs, aggregate, costs = await plan_case(db_path, target_ratio="1.1")
    plan = build_plan(inputs, aggregate, costs)
    assert plan.selected_side == "watch" and plan.watch_reasons == ("invalid_price_geometry",)
    assert plan.short.target_price.startswith("-") and not plan.short.geometry_valid
    assert plan.short.target_scenario is None and plan.short.trigger is None
    assert plan.long.geometry_valid and plan.long.target_scenario is not None


async def test_exact_zero_net_target_stays_watch(db_path: Path) -> None:
    inputs, aggregate, costs = await plan_case(db_path, rate="0.05", fee="0")
    plan = build_plan(inputs, aggregate, costs)
    assert plan.long.target_scenario is not None and plan.long.target_scenario.net_return == "0"
    assert plan.selected_side == "watch" and plan.watch_reasons == ("nonpositive_net_target",)


async def test_clock_counts_are_not_claimed_as_multiple_independent_rate_quotes(
    db_path: Path,
) -> None:
    inputs, aggregate, costs = await plan_case(db_path, first_hours=1)
    quote = costs.quote
    following = quote.funding_time + timedelta(hours=1)
    raw = {**quote.raw, "nextFundingTime": str(int(following.timestamp() * 1000))}
    from packages.core_v3.feature_store.funding_adapter import funding_source_id

    costs = costs.model_copy(
        update={
            "quote": quote.model_copy(
                update={
                    "next_funding_time": following,
                    "raw": raw,
                    "source_id": funding_source_id(inputs.symbol, raw),
                }
            )
        }
    )
    plan = build_plan(inputs, aggregate, costs)
    assert plan.funding.settlement_count == 4
    assert plan.funding.published_time_count == 2 and plan.funding.projected_time_count == 2
    assert "不代表独立资金费报价" in plan.funding.clock_count_label
    assert "全部结算沿用同一冻结预估费率" in plan.funding.projection_label
    assert (
        plan.long.target_scenario is not None
        and plan.long.target_scenario.signed_funding_estimate == "0.004"
    )


async def test_shallow_frozen_nan_is_rejected_before_json_can_replace_it_with_null(
    db_path: Path,
) -> None:
    from packages.core_v3.feature_store.funding_adapter import funding_source_id

    inputs, aggregate, costs = await plan_case(db_path)
    original = costs.quote.raw
    null_identity = funding_source_id(inputs.symbol, {**original, "extension": None})
    quote = costs.quote.model_copy(
        update={"raw": {**original, "extension": float("nan")}, "source_id": null_identity}
    )
    corrupted = costs.model_copy(update={"quote": quote})
    with pytest.raises(CoreError):
        build_plan(inputs, aggregate, corrupted)
