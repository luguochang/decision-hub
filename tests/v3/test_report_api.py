"""公开报告仅在真实终态可见，JSON重启后可独立验证。"""

from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.api_v3.main import create_app
from apps.api_v3.research_routes import progress
from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.reporting.snapshot import load_snapshot
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.request_queue import RequestStatus, ResearchRequest
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.stage_publish import PublishStage
from packages.core_v3.research.state_machine import ResearchRun, ResearchStage

from .research.test_review_stage import review_runner
from .research.test_review_stage_support import ReviewHarness
from .research.test_review_stage_support import plan_harness as plan_harness
from .research.test_review_stage_support import review_harness as review_harness


def no_database(*args: object, **kwargs: object) -> None:
    pytest.fail("export used DB")


def research_request(run: ResearchRun) -> ResearchRequest:
    return ResearchRequest(
        run.run_id,
        run.symbol,
        run.horizon,
        RequestStatus.SETTLED,
        run.created_at,
        run.updated_at,
        None,
        None,
    )


def assert_corrupt_report_rejected(reports: ReportStore, report_id: str) -> None:
    stored = reports.get_published(report_id)
    assert stored is not None
    path = reports.directory / f"{stored.record.snapshot_sha256}.json"
    path.write_bytes(b"corrupted")
    with TestClient(create_app(db_path=reports.db_path, reports=reports)) as client:
        broken = client.get(f"/api/v3/reports/{report_id}")
        assert broken.status_code == 409
        assert broken.json()["detail"]["code"] == "replay_mismatch"
        assert client.get(f"/api/v3/reports/{report_id}/json").status_code == 409


def assert_foreign_report_rejected(
    harness: ReviewHarness, reports: ReportStore, request: ResearchRequest, report_id: str
) -> None:
    runs = harness.forecast.env.runs
    original = runs.get_run("r1")
    assert original is not None
    other = runs.create_run("other-request", original.symbol, original.horizon, original.as_of)
    request = replace(request, request_id=other.run_id)
    other = runs.transition(
        other.run_id, ResearchStage.PREPARE, {"report_id": report_id}, other.version
    )
    assert progress(request, other, reports).report_id is None
    for stage in (
        ResearchStage.EVIDENCE,
        ResearchStage.FORECAST,
        ResearchStage.PLAN,
        ResearchStage.REVIEW,
        ResearchStage.PUBLISH,
        ResearchStage.DONE,
    ):
        other = runs.transition(other.run_id, stage, other.checkpoint, other.version)
    with pytest.raises(CoreError) as error:
        progress(request, other, reports)
    assert error.value.code is ErrorCode.STAGE_TRANSITION_INVALID


async def test_pending_is_hidden_and_published_report_survives_api_restart(
    review_harness: ReviewHarness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = review_harness.forecast.env
    run = await review_runner(review_harness).run_until("r1", ResearchStage.REVIEW)
    reports = ReportStore(env.runs.db_path, tmp_path / "reports")
    stage = PublishStage(
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        reports,
        workspace_path=tmp_path,
        session_logs=env.logs,
    )
    attempt = env.executions.begin(run)
    context = StageContext(env.executions, run, attempt.attempt_id)
    result = await stage.execute(context)
    report_id = result.checkpoint["report_id"]
    assert isinstance(report_id, str)
    request = research_request(run)
    with TestClient(create_app(db_path=env.runs.db_path, reports=reports)) as client:
        assert client.get(f"/api/v3/reports/{report_id}").status_code == 404
        assert client.get(f"/api/v3/reports/{report_id}/json").status_code == 404
    assert progress(request, context.run, reports).report_id is None
    complete = env.executions.complete(
        attempt.attempt_id,
        ResearchStage.DONE,
        result.checkpoint,
        context.run.version,
    )
    assert progress(request, complete, reports).report_id == report_id
    reopened = ReportStore(env.runs.db_path, tmp_path / "reports")
    with TestClient(create_app(db_path=env.runs.db_path, reports=reopened)) as client:
        response = client.get(f"/api/v3/reports/{report_id}")
        assert response.status_code == 200
        body = response.json()
        assert body["report_id"] == report_id and body["review"]["verdict"] == "approve"
        assert body["plan"]["costs"]["policy"]["label"] == "PAPER成本政策，非账户实测费率"
        assert "samples" not in response.text and "model_turns" not in response.text
        exported = client.get(f"/api/v3/reports/{report_id}/json")
        assert exported.status_code == 200
        assert "attachment" in exported.headers["content-disposition"]
        detached = tmp_path / "export.json"
        detached.write_bytes(exported.content)
    with monkeypatch.context() as isolated:
        isolated.setattr("sqlite3.connect", no_database)
        snapshot = load_snapshot(detached)
    assert snapshot.body.run.run_id == "r1" and len(snapshot.body.session_logs) == 5
    assert_foreign_report_rejected(review_harness, reopened, request, report_id)
    assert_corrupt_report_rejected(reopened, report_id)


def test_unknown_report_and_malformed_ids_do_not_expose_paths(tmp_path: Path) -> None:
    with TestClient(create_app(db_path=tmp_path / "api.sqlite3")) as client:
        assert client.get("/api/v3/reports/report-" + "0" * 64).status_code == 404
        assert client.get("/api/v3/reports/not-a-report").status_code == 422
        assert client.get("/api/v3/reports/report-" + "0" * 64 + "/json").status_code == 404


def test_report_database_injection_must_match_api_database(tmp_path: Path) -> None:
    reports = ReportStore(tmp_path / "other.sqlite3", tmp_path / "reports")
    with pytest.raises(ValueError):
        create_app(db_path=tmp_path / "api.sqlite3", reports=reports)
