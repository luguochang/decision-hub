"""审核受理不明只观察，实际成功或坏业务原答恢复时只回放。"""

from copy import deepcopy
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchState

from .test_model_turn_support import SimulatedCrash
from .test_review_stage import review_runner
from .test_review_stage_support import ReviewHarness
from .test_review_stage_support import plan_harness as plan_harness
from .test_review_stage_support import review_harness as review_harness


async def test_unknown_accepted_review_resumes_by_observation_without_second_prompt(
    review_harness: ReviewHarness,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    value.backend.crash_after_user = True
    with pytest.raises(SimulatedCrash):
        await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    stopped = env.runs.get_run("r1")
    assert stopped is not None and stopped.stage is ResearchStage.REVIEW
    assert "review" not in stopped.checkpoint and len(value.backend.prompts) == 1
    value.backend.history[value.backend.pending_session].extend(value.backend.pending_frames)
    complete = await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    assert complete.stage is ResearchStage.PUBLISH and len(value.backend.prompts) == 1
    turns = cast(dict[str, JsonValue], complete.checkpoint["model_turns"])
    assert cast(dict[str, JsonValue], turns["review:independent"])["mode"] == "observe"
    assert value.backend.calls.count("session/create") == 1


async def test_success_saved_before_stage_commit_is_replayed_offline_after_crash(
    review_harness: ReviewHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    original = ExecutionStore.complete

    def interrupted_commit(*args: object, **kwargs: object) -> None:
        raise SimulatedCrash

    monkeypatch.setattr(ExecutionStore, "complete", interrupted_commit)
    with pytest.raises(SimulatedCrash):
        await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    stopped = env.runs.get_run("r1")
    assert stopped is not None and isinstance(stopped.checkpoint["review"], dict)
    old = deepcopy(stopped.checkpoint["review"])
    calls = list(value.backend.calls)
    monkeypatch.setattr(ExecutionStore, "complete", original)
    complete = await review_runner(value, offline=True).run_until("r1", ResearchStage.REVIEW)
    assert complete.stage is ResearchStage.PUBLISH and value.backend.calls == calls
    history = complete.checkpoint["review_history"]
    assert isinstance(history, list) and len(history) == 1
    assert isinstance(history[0], dict) and history[0]["review"] == old
    turns = cast(dict[str, JsonValue], complete.checkpoint["model_turns"])
    assert cast(dict[str, JsonValue], turns["review:independent"])["mode"] == "replay"


async def test_bad_review_business_is_preserved_and_only_replays_rejection(
    review_harness: ReviewHarness,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    value.backend.response["summary"] = " "
    with pytest.raises(CoreError) as caught:
        await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    assert caught.value.code is ErrorCode.REVIEW_REJECTED
    failed = env.runs.get_run("r1")
    assert failed is not None and failed.state is ResearchState.FAILED
    assert "review" not in failed.checkpoint
    before = list(value.backend.calls)
    with pytest.raises(CoreError) as restored:
        await review_runner(value, offline=True).resume_failed("r1", ResearchStage.REVIEW)
    assert restored.value.code is ErrorCode.REVIEW_REJECTED and value.backend.calls == before
    current = env.runs.get_run("r1")
    assert current is not None and "review" not in current.checkpoint
    turns = cast(dict[str, JsonValue], current.checkpoint["model_turns"])
    assert cast(dict[str, JsonValue], turns["review:independent"])["turn_recorded"] is True


async def test_unknown_session_creation_is_not_an_approval_or_a_prompt_retry(
    review_harness: ReviewHarness,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    value.backend.create_lost = True
    with pytest.raises(CoreError):
        await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    assert not value.backend.prompts
    before = list(value.backend.calls)
    with pytest.raises(CoreError):
        await review_runner(value).resume_failed("r1", ResearchStage.REVIEW)
    assert value.backend.calls == before and not value.backend.prompts
    failed = env.runs.get_run("r1")
    assert failed is not None and "review" not in failed.checkpoint


async def test_log_commit_crash_after_real_outcome_recovers_offline_without_new_prompt(
    review_harness: ReviewHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    original = SessionLogStore.append

    def crash_log(*args: object, **kwargs: object) -> int:
        raise SimulatedCrash

    monkeypatch.setattr(SessionLogStore, "append", crash_log)
    with pytest.raises(SimulatedCrash):
        await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    stopped = env.runs.get_run("r1")
    assert stopped is not None and "review" not in stopped.checkpoint
    assert len(value.backend.prompts) == 1
    calls = list(value.backend.calls)
    monkeypatch.setattr(SessionLogStore, "append", original)
    complete = await review_runner(value, offline=True).run_until("r1", ResearchStage.REVIEW)
    assert complete.stage is ResearchStage.PUBLISH and value.backend.calls == calls
    decision = complete.checkpoint["review"]
    assert isinstance(decision, dict) and isinstance(decision["session_id"], str)
    assert len(env.logs.read(decision["session_id"])) == 4
