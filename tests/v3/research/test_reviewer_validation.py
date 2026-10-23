"""审核原件的独立上下文、冻结输入和序列化边界不能由缓存伪造。"""

import json
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.funding_adapter import funding_source_id
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.planner import build_plan
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.model_turn_models import RecordedModelTurn
from packages.core_v3.research.review_models import ReviewDecision
from packages.core_v3.research.reviewer import IndependentReviewer
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import (
    JsonValue,
    ResearchStage,
    ResearchState,
    ResearchStore,
)

from .test_reviewer_support import ReviewProofExecutor, review_case


class FalseProofExecutor(ReviewProofExecutor):
    def __init__(self, kind: str, value: str) -> None:
        super().__init__()
        self.kind, self.value = kind, value

    async def complete(
        self,
        context: StageContext,
        *,
        slot: str,
        input_manifest: dict[str, JsonValue],
        prompt: str,
        session_id: str | None = None,
    ) -> RecordedModelTurn:
        turn = await super().complete(
            context, slot=slot, input_manifest=input_manifest, prompt=prompt, session_id=session_id
        )
        if self.kind == "input_sha":
            return replace(turn, input_sha256=self.value)
        return replace(turn, result=replace(turn.result, **{self.kind: self.value}))


@pytest.mark.parametrize("kind", ["input_sha", "session_id", "request_id"])
async def test_false_or_nonindependent_native_proof_never_creates_an_approval(
    db_path: Path, kind: str
) -> None:
    context, inputs = await review_case(db_path)
    value = "a" * 64 if kind == "input_sha" else getattr(inputs.parents.forecast.views[0], kind)
    with pytest.raises(CoreError) as caught:
        await IndependentReviewer(FalseProofExecutor(kind, value)).review(context, inputs)
    assert caught.value.code is (
        ErrorCode.REPLAY_MISMATCH if kind == "input_sha" else ErrorCode.REVIEW_REJECTED
    )
    assert (
        context.run.checkpoint["review_raw_saved"] is True
        and "review" not in context.run.checkpoint
    )


@pytest.mark.parametrize("kind", ["stage", "state", "superseded"])
async def test_noncurrent_review_owner_is_rejected_before_executor(
    db_path: Path, kind: str
) -> None:
    context, inputs = await review_case(db_path)
    executions = ExecutionStore(ResearchStore(db_path))
    if kind == "superseded":
        executions.begin(context.run)
    else:
        run = replace(
            context.run,
            **(
                {"stage": ResearchStage.FORECAST}
                if kind == "stage"
                else {"state": ResearchState.PUBLISHED}
            ),
        )
        context = StageContext(executions, run, context.attempt_id)
    executor = ReviewProofExecutor()
    with pytest.raises(CoreError):
        await IndependentReviewer(executor).review(context, inputs)
    assert executor.calls == []


@pytest.mark.parametrize(
    "kind",
    [
        "schema",
        "bool_schema",
        "extra",
        "missing",
        "identity",
        "naive",
        "plan_sha",
        "forecast_sha",
        "cost_sha",
        "evidence_sha",
        "input_sha",
        "role",
        "slot",
        "original",
        "bool_turn",
        "session",
        "binding_role",
        "binding_plan",
        "binding_citation",
    ],
)
async def test_serialized_review_rechecks_proof_sources_and_original_response(
    db_path: Path, kind: str
) -> None:
    context, inputs = await review_case(db_path)
    decision = await IndependentReviewer(ReviewProofExecutor()).review(context, inputs)
    raw = json.loads(decision.model_dump_json())
    direct = {
        "schema": ("schema_version", 2),
        "bool_schema": ("schema_version", True),
        "extra": ("approved", True),
        "identity": ("run_id", "other"),
        "naive": ("as_of", decision.as_of.replace(tzinfo=None).isoformat()),
        "plan_sha": ("plan_sha256", "a" * 64),
        "forecast_sha": ("forecast_sha256", "a" * 64),
        "cost_sha": ("cost_manifest_sha256", "a" * 64),
        "evidence_sha": ("evidence_sha256", "a" * 64),
        "input_sha": ("input_sha256", "a" * 64),
        "role": ("role", "综合判断"),
        "slot": ("slot", "forecast:macro"),
        "bool_turn": ("turn", True),
        "session": ("session_id", inputs.parents.inputs.evidence.session_id),
    }
    if kind in direct:
        field, value = direct[kind]
        raw[field] = value
    elif kind == "missing":
        del raw["original_response"]
    elif kind == "original":
        raw["original_response"]["summary"] = "注入并非原答的结论"
    elif kind == "binding_role":
        raw["input_manifest"]["role"] = "宏观视角"
    elif kind == "binding_plan":
        raw["input_manifest"]["materials"]["plan"]["long"]["target_price"] = "1"
    else:
        raw["findings"] = [
            {"severity": "minor", "message": "伪来源", "evidence_source_ids": ["unknown"]}
        ]
        raw["original_response"]["findings"] = raw["findings"]
    with pytest.raises((ValidationError, CoreError)):
        ReviewDecision.model_validate_json(json.dumps(raw))


async def test_nan_parent_cannot_be_normalized_to_the_frozen_null_original(db_path: Path) -> None:
    context, inputs = await review_case(db_path)
    quote = inputs.parents.costs.quote
    original = {**quote.raw, "extension": None}
    costs = inputs.parents.costs.model_copy(
        update={
            "quote": quote.model_copy(
                update={
                    "raw": original,
                    "source_id": funding_source_id(quote.symbol, original),
                }
            )
        }
    )
    plan = build_plan(inputs.parents.inputs, inputs.parents.forecast, costs)
    context.save_checkpoint(
        {**context.run.checkpoint, "plan": cast(dict[str, JsonValue], plan.model_dump(mode="json"))}
    )
    inputs = replace(
        inputs,
        parents=replace(inputs.parents, costs=costs),
        plan=plan,
        input_manifest={
            **inputs.input_manifest,
            "plan_sha256": digest(plan.model_dump(mode="json")),
            "cost_manifest_sha256": costs.manifest_sha256,
        },
    )
    mutated = costs.model_copy(
        update={
            "quote": costs.quote.model_copy(
                update={
                    "raw": {**original, "extension": float("nan")},
                }
            )
        }
    )
    inputs = replace(
        inputs,
        parents=replace(inputs.parents, costs=mutated),
        plan=plan.model_copy(update={"costs": mutated}),
    )
    executor = ReviewProofExecutor()
    with pytest.raises(CoreError):
        await IndependentReviewer(executor).review(context, inputs)
    assert executor.calls == [] and "review" not in context.run.checkpoint
