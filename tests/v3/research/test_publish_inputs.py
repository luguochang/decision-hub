"""发布仅消费原生批准证明，完整业务JSON不能自行证明批准。"""

from copy import deepcopy
from dataclasses import replace
from typing import cast

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.research.publish_inputs import load_publish_inputs
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from .test_review_stage import review_runner
from .test_review_stage_support import ReviewHarness
from .test_review_stage_support import plan_harness as plan_harness
from .test_review_stage_support import review_harness as review_harness


async def test_native_approval_creates_stable_identity_without_writing_anything(
    review_harness: ReviewHarness,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    run = await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    before, calls = deepcopy(run.checkpoint), list(value.backend.calls)
    loaded = await load_publish_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=value.workspace,
        session_logs=env.logs,
    )
    assert loaded.review.verdict == "approve"
    assert loaded.review.model_dump(mode="json") == run.checkpoint["review"]
    assert loaded.identity.run_id == loaded.inputs.plan.run_id == "r1"
    assert loaded.identity.review_attempt_id == loaded.review.attempt_id
    assert loaded.identity.review_input_sha256 == loaded.review.input_sha256
    assert loaded.identity.plan_sha256 == digest(loaded.inputs.plan.model_dump(mode="json"))
    assert loaded.identity.review_sha256 == digest(loaded.review.model_dump(mode="json"))
    again = await load_publish_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=value.workspace,
        session_logs=env.logs,
    )
    assert again == loaded and len(loaded.identity.business_sha256) == 64
    assert loaded.identity.report_id == again.identity.report_id
    current = env.runs.get_run("r1")
    assert current is not None and current.version == run.version and current.checkpoint == before
    assert value.backend.calls == calls and "report_id" not in current.checkpoint


@pytest.mark.parametrize(
    "damage", ["missing", "missing_default", "summary", "owner", "input_sha", "cache", "nan"]
)
async def test_cached_or_tampered_review_never_becomes_a_publication(
    review_harness: ReviewHarness,
    damage: str,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    run = await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    checkpoint = deepcopy(run.checkpoint)
    decision = cast(dict[str, JsonValue], checkpoint["review"])
    if damage == "missing":
        del checkpoint["review"]
    elif damage == "missing_default":
        del decision["role"]
    elif damage == "summary":
        decision["summary"] = "合成的另一结论"
        cast(dict[str, JsonValue], decision["original_response"])["summary"] = decision["summary"]
    elif damage == "owner":
        decision["attempt_id"] = "foreign"
    elif damage == "input_sha":
        decision["input_sha256"] = "0" * 64
    elif damage == "cache":
        checkpoint["review"] = {"approved": True}
    else:
        decision["unapproved"] = float("nan")
    selected = (
        replace(run, checkpoint=checkpoint)
        if damage == "nan"
        else env.runs.save_checkpoint(
            "r1",
            checkpoint,
            run.version,
        )
    )
    before = list(value.backend.calls)
    with pytest.raises(CoreError):
        await load_publish_inputs(
            selected,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=value.workspace,
            session_logs=env.logs,
        )
    current = env.runs.get_run("r1")
    assert current is not None and current.version == selected.version
    assert "report_id" not in current.checkpoint and value.backend.calls == before


async def test_real_revise_cannot_publish_even_if_stage_is_manually_advanced(
    review_harness: ReviewHarness,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    value.backend.response = {
        "verdict": "revise",
        "summary": "合成审核要求修订",
        "findings": [{"severity": "major", "message": "仍需核验", "evidence_source_ids": []}],
    }
    run = await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    for stage in (
        ResearchStage.FORECAST,
        ResearchStage.PLAN,
        ResearchStage.REVIEW,
        ResearchStage.PUBLISH,
    ):
        run = env.runs.transition("r1", stage, run.checkpoint, run.version)
    with pytest.raises(CoreError):
        await load_publish_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=value.workspace,
            session_logs=env.logs,
        )
    assert len(value.backend.prompts) == 1 and "report_id" not in run.checkpoint


async def test_pending_review_and_forged_run_stage_are_not_publishable(
    review_harness: ReviewHarness,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    for selected in (run, replace(run, stage=ResearchStage.PUBLISH)):
        with pytest.raises(CoreError):
            await load_publish_inputs(
                selected,
                env.features,
                env.artifacts,
                env.cassettes,
                env.executions,
                workspace_path=value.workspace,
            )
    assert not value.backend.prompts
