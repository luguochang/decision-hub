"""旧批准在新输入校验前清除并归档，CAS任一侧崩溃不重复归档。"""

from copy import deepcopy
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.research import stage_review as stage_module
from packages.core_v3.research.review_inputs import VerifiedReviewInputs
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from .test_model_turn_support import SimulatedCrash
from .test_review_stage import review_runner
from .test_review_stage_support import ReviewHarness
from .test_review_stage_support import plan_harness as plan_harness
from .test_review_stage_support import review_harness as review_harness

OLD: dict[str, JsonValue] = {"verdict": "approve", "summary": "旧业务缓存不能作为本轮成功"}


@pytest.mark.parametrize("point", ["before_handler", "after_archive"])
async def test_archive_crash_restarts_once_and_old_approval_cannot_skip_model(
    review_harness: ReviewHarness,
    monkeypatch: pytest.MonkeyPatch,
    point: str,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    run = env.runs.save_checkpoint("r1", {**run.checkpoint, "review": deepcopy(OLD)}, run.version)
    original = stage_module.load_review_inputs
    if point == "before_handler":
        env.executions.begin(run)
    else:

        async def crash(*args: object, **kwargs: object) -> VerifiedReviewInputs:
            raise SimulatedCrash

        monkeypatch.setattr(stage_module, "load_review_inputs", crash)
        with pytest.raises(SimulatedCrash):
            await review_runner(value).run_until("r1", ResearchStage.REVIEW)
        monkeypatch.setattr(stage_module, "load_review_inputs", original)
    complete = await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    assert complete.stage is ResearchStage.PUBLISH and len(value.backend.prompts) == 1
    assert complete.checkpoint["review_history"] == [{"sha256": digest(OLD), "review": OLD}]
    assert complete.checkpoint["review"] != OLD


async def test_invalid_current_plan_archives_approval_before_refusing_model_charge(
    review_harness: ReviewHarness,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    checkpoint = deepcopy(run.checkpoint)
    checkpoint["review"] = deepcopy(OLD)
    plan = cast(dict[str, JsonValue], checkpoint["plan"])
    cast(dict[str, JsonValue], plan["long"])["entry_price"] = "999999999"
    env.runs.save_checkpoint("r1", checkpoint, run.version)
    with pytest.raises(CoreError) as caught:
        await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    assert caught.value.code is ErrorCode.STAGE_TRANSITION_INVALID
    failed = env.runs.get_run("r1")
    assert failed is not None and "review" not in failed.checkpoint
    assert failed.checkpoint["review_history"] == [{"sha256": digest(OLD), "review": OLD}]
    assert not value.backend.prompts and "review:independent" not in cast(
        dict[str, JsonValue], failed.checkpoint["model_turns"]
    )


async def test_existing_identical_history_entry_is_not_duplicated(
    review_harness: ReviewHarness,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    history: list[JsonValue] = [{"sha256": digest(OLD), "review": OLD}]
    env.runs.save_checkpoint(
        "r1",
        {**run.checkpoint, "review": deepcopy(OLD), "review_history": history},
        run.version,
    )
    complete = await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    assert (
        complete.stage is ResearchStage.PUBLISH and complete.checkpoint["review_history"] == history
    )


async def test_malformed_archive_is_explicit_rejection_before_any_model_call(
    review_harness: ReviewHarness,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    env.runs.save_checkpoint(
        "r1",
        {**run.checkpoint, "review": OLD, "review_history": "broken"},
        run.version,
    )
    with pytest.raises(CoreError) as caught:
        await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    assert caught.value.code is ErrorCode.STAGE_TRANSITION_INVALID and not value.backend.calls
