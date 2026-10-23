"""独立审核每次解析真实原答，缓存不能绕过业务或来源验证。"""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.research.review_bindings import (
    make_review_binding,
    review_materials,
    review_prompt,
)
from packages.core_v3.research.review_models import ReviewDecision
from packages.core_v3.research.reviewer import IndependentReviewer
from packages.core_v3.research.state_machine import JsonValue

from .test_review_models import response
from .test_reviewer_support import ReviewProofExecutor, review_case


async def test_review_records_native_identity_and_verified_compact_materials(db_path: Path) -> None:
    context, inputs = await review_case(db_path)
    executor = ReviewProofExecutor()
    decision = await IndependentReviewer(executor).review(context, inputs)
    assert decision.verdict == "approve" and decision.summary == response()["summary"]
    assert decision.attempt_id == context.attempt_id and decision.run_id == inputs.plan.run_id
    assert decision.as_of == inputs.plan.as_of and decision.target_end == inputs.plan.target_end
    assert decision.plan_sha256 == digest(inputs.plan.model_dump(mode="json"))
    assert decision.forecast_sha256 == inputs.plan.forecast_sha256
    assert decision.cost_manifest_sha256 == inputs.plan.cost_inputs_sha256
    assert decision.evidence_sha256 == digest(
        inputs.parents.inputs.evidence.model_dump(mode="json")
    )
    assert decision.input_sha256 == digest(make_review_binding(inputs))
    assert decision.original_response == response() and decision.turn == 1 and decision.end_seq == 3
    assert (
        decision.session_id == "synthetic:forecast-session"
        and decision.request_id == "synthetic:forecast-request"
    )
    assert context.run.checkpoint["review_raw_saved"] is True
    assert context.run.checkpoint["review"] == decision.model_dump(mode="json")
    slot, manifest, prompt = executor.calls[0]
    assert slot == "review:independent" and manifest == make_review_binding(inputs)
    assert prompt == review_prompt(review_materials(inputs))
    assert '"samples"' not in prompt and '"journal"' not in prompt
    assert "宏观视角" in prompt and "市场资金与衍生品" in prompt and "价格与反方核对" in prompt
    assert inputs.plan.costs.policy.label in prompt
    assert ReviewDecision.model_validate_json(decision.model_dump_json()) == decision


@pytest.mark.parametrize(
    "kind", ["run", "asof", "plan", "forecast", "cost", "evidence", "manifest", "nan", "owner"]
)
async def test_invalid_or_stale_inputs_fail_before_executor(db_path: Path, kind: str) -> None:
    context, inputs = await review_case(db_path)
    plan, parents = inputs.plan, inputs.parents
    if kind == "run":
        plan = plan.model_copy(update={"run_id": "other"})
    elif kind == "asof":
        plan = plan.model_copy(update={"as_of": plan.as_of + timedelta(seconds=1)})
    elif kind == "plan":
        plan = plan.model_copy(update={"selected_side": "short"})
    elif kind == "forecast":
        parents = replace(
            parents, forecast=parents.forecast.model_copy(update={"disagreement": 0.99})
        )
    elif kind == "cost":
        parents = replace(parents, costs=parents.costs.model_copy(update={"run_id": "other"}))
    elif kind == "evidence":
        context.save_checkpoint({**context.run.checkpoint, "evidence": {"new_round": True}})
    elif kind == "owner":
        inputs = replace(inputs, input_manifest={**inputs.input_manifest, "plan_attempt_id": ""})
    else:
        value: JsonValue = float("nan") if kind == "nan" else "forged"
        inputs = replace(inputs, input_manifest={**inputs.input_manifest, "unexpected": value})
    executor = ReviewProofExecutor()
    with pytest.raises(CoreError):
        await IndependentReviewer(executor).review(
            context, replace(inputs, plan=plan, parents=parents)
        )
    assert executor.calls == []
    assert (
        "review_raw_saved" not in context.run.checkpoint and "review" not in context.run.checkpoint
    )


@pytest.mark.parametrize(
    "kind", ["unknown_source", "empty_summary", "approve_major", "extra", "revise_empty"]
)
async def test_bad_business_keeps_raw_and_clears_cached_approval(db_path: Path, kind: str) -> None:
    context, inputs = await review_case(db_path)
    executor = ReviewProofExecutor()
    reviewer = IndependentReviewer(executor)
    await reviewer.review(context, inputs)
    raw = response()
    if kind == "unknown_source":
        raw["findings"] = [
            {"severity": "minor", "message": "合成问题", "evidence_source_ids": ["invented"]}
        ]
    elif kind == "empty_summary":
        raw["summary"] = " "
    elif kind == "approve_major":
        raw["findings"] = [
            {"severity": "major", "message": "合成主要问题", "evidence_source_ids": []}
        ]
    elif kind == "extra":
        raw["probabilities"] = {"up": 1}
    else:
        raw["verdict"] = "revise"
    executor.response = raw
    with pytest.raises(CoreError) as caught:
        await reviewer.review(context, inputs)
    assert caught.value.code is ErrorCode.REVIEW_REJECTED
    assert (
        context.run.checkpoint["review_raw_saved"] is True
        and "review" not in context.run.checkpoint
    )
    assert len(executor.calls) == 2


async def test_revision_with_current_source_is_not_defaulted_to_approval(db_path: Path) -> None:
    context, inputs = await review_case(db_path)
    raw: dict[str, JsonValue] = {
        "verdict": "revise",
        "summary": "合成审核要求重做证据。",
        "findings": [
            {"severity": "major", "message": "需复核反证。", "evidence_source_ids": ["synthetic:0"]}
        ],
    }
    decision = await IndependentReviewer(ReviewProofExecutor(raw)).review(context, inputs)
    assert decision.verdict == "revise" and decision.findings[0].evidence_source_ids == (
        "synthetic:0",
    )
    assert cast(dict[str, JsonValue], context.run.checkpoint["review"])["verdict"] == "revise"
