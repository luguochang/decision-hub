"""真实审核批准属于原方案；显式修订后必须重新独立审核。"""

from typing import cast

from packages.core_v3.forecast.input_models import digest
from packages.core_v3.research.model_turn import ModelTurnExecutor
from packages.core_v3.research.reviewer import IndependentReviewer
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.stage_review import ReviewStage
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from .test_plan import plan_runner
from .test_review_stage import review_runner
from .test_review_stage_support import ReviewHarness
from .test_review_stage_support import plan_harness as plan_harness
from .test_review_stage_support import review_harness as review_harness


async def test_new_plan_round_never_reuses_previous_real_approved_model_turn(
    review_harness: ReviewHarness,
) -> None:
    value, env = review_harness, review_harness.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    attempt = env.executions.begin(run)
    context = StageContext(env.executions, run, attempt.attempt_id)
    stage = ReviewStage(
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        IndependentReviewer(
            ModelTurnExecutor(
                env.cassettes,
                env.logs,
                value.workspace,
                manager_factory=value.backend.factory,
            )
        ),
        workspace_path=value.workspace,
        session_logs=env.logs,
    )
    result = await stage.execute(context)
    assert result.next_stage is ResearchStage.PUBLISH
    old = context.run.checkpoint["review"]
    # 显式退回使用真实 completed owner，模拟发布前再次修订。
    env.executions.complete(
        attempt.attempt_id, ResearchStage.EVIDENCE, result.checkpoint, context.run.version
    )
    env.connection.offline = False
    await env.runner.run_until("r1", ResearchStage.EVIDENCE)
    env.connection.offline = True
    await value.forecast.runner.run_until("r1", ResearchStage.FORECAST)
    await plan_runner(env, value.workspace).run_until("r1", ResearchStage.PLAN)
    value.backend.response = {
        "verdict": "revise",
        "summary": "新方案需要再次核对",
        "findings": [{"severity": "major", "message": "重新核对证据", "evidence_source_ids": []}],
    }
    revised = await review_runner(value).run_until("r1", ResearchStage.DONE)
    assert revised.stage is ResearchStage.EVIDENCE and len(value.backend.prompts) == 2
    assert value.backend.prompts[0]["sessionId"] != value.backend.prompts[1]["sessionId"]
    assert revised.checkpoint["review_history"] == [{"sha256": digest(old), "review": old}]
    assert cast(dict[str, JsonValue], revised.checkpoint["review"])["verdict"] == "revise"
    history = cast(dict[str, JsonValue], revised.checkpoint["model_turn_history"])
    assert len(cast(list[JsonValue], history["review:independent"])) == 1
