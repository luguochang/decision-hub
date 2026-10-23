"""实际退回方案的兼容重放与解除观望约束；不调用网络/模型。"""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.forecast.plan_policy import plan_labels
from packages.core_v3.forecast.planner import build_plan
from packages.core_v3.research.review_models import ReviewDecision

from .test_plan_support import plan_case

FIXTURE = Path(__file__).parents[1] / "fixtures/review/rejected_watch.json"


def test_actual_rejected_plan_and_review_preserve_original_canonical_hashes() -> None:
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))["review"]
    decision = ReviewDecision.model_validate_json(json.dumps(raw, ensure_ascii=False))
    plan = PlanBundle.model_validate_json(json.dumps(raw["input_manifest"]["materials"]["plan"]))
    assert decision.verdict == "revise" and len(decision.findings) == 4
    assert digest(decision.model_dump(mode="json")) == (
        "2adc1c465ab4f0f2a8393acffba11d5497ce883f95b6b8180d04160d487d00f7"
    )
    assert digest(plan.model_dump(mode="json")) == (
        "2e8fc9ca0709ee8a620ba95d54e5a8f9e3be376bfe10698c7030c7a230b7053e"
    )


async def test_new_policy_closes_recorded_release_and_execution_findings(db_path: Path) -> None:
    inputs, forecast, costs = await plan_case(db_path, vector=(0.1, 0.2, 0.7))
    old = build_plan(inputs, forecast, costs)
    new = build_plan(inputs, forecast, costs, schema_version=2)
    assert old.schema_version == 1 and new.schema_version == 2
    assert (new.long, new.short, new.funding) == (old.long, old.short, old.funding)
    assert new.selected_side == "watch" and new.expected_value is None
    release = "；".join(new.release_conditions)
    for required in (
        "新冻结研究",
        "证据",
        "独立审核",
        "成本",
        "滑点",
        "互斥",
        "有效止损止盈几何",
        "目标净情景为正",
    ):
        assert required in release
    assert "未纳入" in new.price_status and "价差" in new.price_status
    assert "观望时多空均不激活" in new.price_status
    assert "整个触发区间" in new.scenario_clock and "重新计算" in new.scenario_clock
    assert PlanBundle.model_validate_json(new.model_dump_json()) == new


async def test_version_tag_cannot_hide_old_unrestricted_policy(db_path: Path) -> None:
    inputs, forecast, costs = await plan_case(db_path, vector=(0.1, 0.2, 0.7))
    raw = json.loads(build_plan(inputs, forecast, costs).model_dump_json())
    raw["schema_version"] = 2
    with pytest.raises(ValidationError):
        PlanBundle.model_validate_json(json.dumps(raw))
    assert plan_labels(1) != plan_labels(2)
