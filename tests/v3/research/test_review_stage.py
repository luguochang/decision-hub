"""独立审核通过才发布，修订明确回证据并立即停止当前调用。"""

from packages.core_v3.research.model_turn import ModelTurnExecutor
from packages.core_v3.research.reviewer import IndependentReviewer
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.stage_review import ReviewStage
from packages.core_v3.research.state_machine import ResearchStage, ResearchState

from .test_review_stage_support import ReviewHarness
from .test_review_stage_support import plan_harness as plan_harness
from .test_review_stage_support import review_harness as review_harness


def review_runner(value: ReviewHarness, *, offline: bool = False) -> ResearchRunner:
    env = value.forecast.env
    executor = ModelTurnExecutor(
        env.cassettes,
        env.logs,
        value.workspace,
        manager_factory=None if offline else value.backend.factory,
    )
    stage = ReviewStage(
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        IndependentReviewer(executor),
        workspace_path=value.workspace,
        session_logs=env.logs,
    )
    return ResearchRunner(env.runs, {ResearchStage.REVIEW: stage})


async def test_approved_review_uses_independent_session_and_moves_to_publish(
    review_harness: ReviewHarness,
) -> None:
    value = review_harness
    complete = await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    assert complete.stage is ResearchStage.PUBLISH and complete.state is ResearchState.RUNNING
    assert isinstance(complete.checkpoint["review"], dict)
    assert complete.checkpoint["review"]["verdict"] == "approve"
    previous_sessions = {str(prompt["sessionId"]) for prompt in value.forecast.backend.prompts}
    previous_sessions.add(value.forecast.env.connection.session_id)
    assert len(value.backend.prompts) == 1
    assert value.backend.prompts[0]["sessionId"] not in previous_sessions
    assert "report_id" not in complete.checkpoint and "review_history" not in complete.checkpoint


async def test_revision_really_pauses_at_evidence_without_reentering_paid_stages(
    review_harness: ReviewHarness,
) -> None:
    value = review_harness
    value.backend.response = {
        "verdict": "revise",
        "summary": "合成审核要求核对反方证据",
        "findings": [
            {"severity": "major", "message": "请复核来源", "evidence_source_ids": ["synthetic:0"]}
        ],
    }
    runner = review_runner(value)
    runner.handlers.update(value.forecast.runner.handlers)
    runner.handlers.update(value.forecast.env.runner.handlers)
    before_evidence = list(value.forecast.env.connection.calls)
    before_forecast = list(value.forecast.backend.calls)
    complete = await runner.run_until("r1", ResearchStage.DONE)
    assert complete.stage is ResearchStage.EVIDENCE and complete.state is ResearchState.RUNNING
    assert isinstance(complete.checkpoint["review"], dict)
    assert complete.checkpoint["review"]["verdict"] == "revise"
    assert value.forecast.env.connection.calls == before_evidence
    assert value.forecast.backend.calls == before_forecast and len(value.backend.prompts) == 1
