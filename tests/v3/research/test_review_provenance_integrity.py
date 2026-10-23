"""审核材料的浅层冻结不能让改写示例或NaN进入付费执行。"""

from copy import deepcopy
from dataclasses import replace
from typing import cast

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.research.review_inputs import load_review_inputs
from packages.core_v3.research.reviewer import IndependentReviewer
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue

from .test_review_stage_support import ReviewHarness
from .test_review_stage_support import plan_harness as plan_harness
from .test_review_stage_support import review_harness as review_harness
from .test_reviewer_support import ReviewProofExecutor


@pytest.mark.parametrize("damage", ["sample_return", "reference", "nan", "extra"])
async def test_altered_compact_provenance_is_rejected_before_model_executor(
    review_harness: ReviewHarness,
    damage: str,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    inputs = await load_review_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=value.workspace,
        session_logs=env.logs,
    )
    assert inputs.audit_provenance is not None
    material = deepcopy(inputs.audit_provenance)
    base = cast(dict[str, JsonValue], material["base_rate"])
    if damage == "sample_return":
        examples = cast(list[JsonValue], base["sample_examples"])
        cast(dict[str, JsonValue], examples[0])["return_rate"] = "999"
    elif damage == "reference":
        reference = cast(dict[str, JsonValue], material["reference_feature"])
        cast(dict[str, JsonValue], reference["data"])["close"] = "999"
    elif damage == "nan":
        base["ignored_extension"] = float("nan")
    else:
        base["ignored_extension"] = {"claimed_independently_verified": True}
    owner = env.executions.begin(run)
    context = StageContext(env.executions, run, owner.attempt_id)
    executor = ReviewProofExecutor()
    with pytest.raises(CoreError):
        await IndependentReviewer(executor).review(
            context, replace(inputs, audit_provenance=material)
        )
    assert executor.calls == [] and "review" not in context.run.checkpoint
