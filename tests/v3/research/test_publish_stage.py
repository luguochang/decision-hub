"""完整原件和实际批准落盘后才完成发布，不再调用模型。"""

from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.stage_publish import PublishStage
from packages.core_v3.research.state_machine import ResearchStage, ResearchState

from .test_publish_stage_support import PublicationHarness
from .test_publish_stage_support import plan_harness as plan_harness
from .test_publish_stage_support import publication_harness as publication_harness
from .test_publish_stage_support import review_harness as review_harness


def publish_runner(value: PublicationHarness) -> ResearchRunner:
    env = value.review.forecast.env
    stage = PublishStage(
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        value.reports,
        workspace_path=value.review.workspace,
        session_logs=env.logs,
    )
    return ResearchRunner(env.runs, {ResearchStage.PUBLISH: stage})


async def test_published_report_is_durable_complete_and_uses_no_more_model_calls(
    publication_harness: PublicationHarness,
) -> None:
    value, env = publication_harness, publication_harness.review.forecast.env
    before = list(value.review.backend.calls)
    complete = await publish_runner(value).run_until("r1", ResearchStage.PUBLISH)
    assert complete.stage is ResearchStage.DONE and complete.state is ResearchState.PUBLISHED
    report_id = complete.checkpoint["report_id"]
    assert isinstance(report_id, str) and report_id
    reopened = ReportStore(env.runs.db_path, value.directory)
    stored = reopened.get_published(report_id)
    assert stored is not None
    assert value.review.backend.calls == before
    assert stored.snapshot.body.run.stage is ResearchStage.PUBLISH
    assert stored.snapshot.body.run.state is ResearchState.RUNNING
    assert len(stored.snapshot.body.session_logs) == 5
    assert all(log.availability == "available" for log in stored.snapshot.body.session_logs)
    assert all(item.known_at < complete.as_of for item in stored.snapshot.body.artifacts)
    assert "pc_readable" not in complete.checkpoint and "qualified" not in complete.checkpoint
