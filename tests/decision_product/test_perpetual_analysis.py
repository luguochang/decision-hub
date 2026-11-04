"""Analysis rows retain failures and use the existing authenticated readers."""

import importlib
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NoReturn, cast

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Engine, Table, create_engine, event
from sqlalchemy.orm import Session

from packages.kernel.decision_hub_kernel.persistence.db import RunRecord, StudyRecord

MODULE = "packages.kernel.decision_hub_kernel.application.perpetual_analysis"
PROBS = [{"outcome_id": k, "value": v} for k, v in
         (("up", "0.4"), ("neutral", "0.2"), ("down", "0.4"))]
AT = datetime(2026, 11, 1, tzinfo=UTC)
Case = tuple[Any, Engine, dict[str, Any], SimpleNamespace, SimpleNamespace, list[str]]


@pytest.fixture
def case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Case]:
    module = importlib.import_module(MODULE)
    engine = create_engine("sqlite:///" + str(tmp_path / "analysis.sqlite3"))
    cast(Table, RunRecord.__table__).create(engine)
    cast(Table, StudyRecord.__table__).create(engine)
    with Session(engine) as session:
        session.add(RunRecord(run_id="r", event_id="e", status="failed",
                              error_code="provider_timeout", created_at=AT, updated_at=AT))
        session.commit()
    statements: list[str] = []
    def observe(c: Any, u: Any, sql: str, p: Any, x: Any, m: Any) -> None:
        statements.append(sql)
    event.listen(engine, "before_cursor_execute", observe)

    admission: dict[str, Any] = {"owner_id": "owner", "run_id": "r",
                 "partition": {"instrument_id": "okx:BTC-USDT-SWAP"},
                 "context": {"horizon": "4h"},
                 "direction_base_rate": {"status": "available", "window_90d": {
                     "status": "available", "probabilities": PROBS}}}
    def identity(session: Session, run: str) -> tuple[dict[str, Any], dict[str, str]]:
        return admission, {"ref": "original", "hash": "a" * 64}
    monkeypatch.setattr(module, "read_perpetual_admission_identity_in_session", identity)
    def unexpected_report(*args: str) -> NoReturn:
        pytest.fail("failed run must not read a report")
    def unexpected_score(*args: str) -> NoReturn:
        pytest.fail("unpublished run must not read a score")
    reports = SimpleNamespace(read=unexpected_report)
    scores = SimpleNamespace(read=unexpected_score)
    query = module.PerpetualAnalysisQuery(
        SimpleNamespace(engine=engine), reports, scores)
    yield query, engine, admission, reports, scores, statements
    engine.dispose()


def saved_report() -> dict[str, Any]:
    return {"payload": {"perpetual_synthesis": {"synthesis": {
        "schema_version": "research-decision-synthesis.v2",
        "market_distribution": {"direction_distribution": {"probabilities": PROBS}},
        "gaps": ["soft_evidence_missing"]}}}, "action_publication": {
            "status": "available", "revision": {"valid_until": "2026-10-29T01:00:00Z",
                "selected_candidate": {"action": "no_change", "target_side": "flat"}}},
            "artifact": {"summary": "证据分歧，保留基准率。"}}


def test_failed_row_keeps_frozen_prior_and_error_without_report(case: Case) -> None:
    query, _, _, _, _, statements = case
    row = query.read("owner", "r")
    assert row["instrument_id"] == "okx:BTC-USDT-SWAP"
    assert row["horizon"] == "4h"
    assert row["run_status"] == "failed"
    assert row["baseline_probabilities"] == PROBS
    assert row["final_probabilities"] is None
    assert row["error_code"] == "provider_timeout"
    assert row["score"] is None
    assert not any(sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
                   for sql in statements)


@pytest.mark.parametrize("status", ["completed", "degraded"])
def test_saved_rows_use_report_and_existing_scoring_reader(case: Case, status: str) -> None:
    query, engine, _, reports, scores, _ = case
    with Session(engine) as session:
        run = session.get(RunRecord, "r")
        assert run is not None
        run.status, run.artifact_id = status, "art"
        session.commit()
    calls: list[tuple[str, str, str]] = []
    def read_report(owner: str, run: str) -> dict[str, Any]:
        calls.append(("report", owner, run))
        return saved_report()
    reports.read = read_report
    result = {"status": "observed", "result": {"actual_category": "down",
              "multiclass_brier": "0.56", "actual_return_fraction": "-0.005"}}
    def read_score(owner: str, run: str) -> dict[str, Any]:
        calls.append(("score", owner, run))
        return result
    scores.read = read_score
    row = query.read("owner", "r")
    assert row["final_probabilities"] == PROBS
    assert row["action"] == {"action": "no_change", "target_side": "flat"}
    assert row["valid_until"] == "2026-10-29T01:00:00Z"
    assert row["gaps"] == ["soft_evidence_missing"]
    assert row["score"] == result
    assert calls == [("report", "owner", "r"), ("score", "owner", "r")]


def test_wrong_owner_cannot_read_even_failed_admission(case: Case) -> None:
    with pytest.raises(PermissionError):
        case[0].read("another-owner", "r")


def test_absent_prior_stays_unknown(case: Case) -> None:
    query, _, admission, _, _, _ = case
    admission.pop("direction_base_rate")
    assert query.read("owner", "r")["baseline_probabilities"] is None


def test_analysis_projects_publication_clock_window_and_account_partition(case: Case) -> None:
    query, engine, admission, reports, scores, _ = case
    admission["partition"].update(
        account_kind="user_declared", account_id="declared", profile_ref="profile")
    with Session(engine) as session:
        run = session.get(RunRecord, "r")
        assert run is not None
        run.status, run.artifact_id = "completed", "art"
        session.commit()
    report = saved_report()
    report["published_at"] = "2026-11-01T00:30:00Z"
    report["payload"]["perpetual_synthesis"]["synthesis"]["as_of"] = "2026-11-01T00:00:00Z"
    report["action_publication"]["target"] = {
        "window_start": "2026-11-01T00:30:00Z", "window_end": "2026-11-01T04:30:00Z"}
    reports.read = lambda *_: report
    scores.read = lambda *_: None
    row = query.read("owner", "r")
    assert row["published_at"] == report["published_at"]
    assert row["forecast_as_of"] == "2026-11-01T00:00:00Z"
    assert row["forecast_window_start"] == "2026-11-01T00:30:00Z"
    assert row["forecast_window_end"] == "2026-11-01T04:30:00Z"
    assert row["partition"] == admission["partition"]


def test_nonperpetual_metadata_is_visible_without_inventing_perpetual_probabilities(
    case: Case, monkeypatch: pytest.MonkeyPatch,
) -> None:
    query, engine, _, _, _, _ = case
    module = importlib.import_module(MODULE)
    def no_admission(session: Session, run: str) -> None:
        return None
    monkeypatch.setattr(module, "read_perpetual_admission_identity_in_session", no_admission)
    with Session(engine) as session:
        session.add(StudyRecord(study_id="s", scope_key="scope", title="FOMC",
                               market="crypto", instrument="BTC-USDT-SWAP",
                               horizon_scope="30m,24h,72h", question_key="event",
                               identity_basis="occurrence", status="active",
                               created_at=AT, updated_at=AT))
        run = session.get(RunRecord, "r")
        assert run is not None
        run.study_id = "s"
        session.commit()
    row = query.read("owner", "r")
    assert row["instrument_id"] == "BTC-USDT-SWAP"
    assert row["horizon"] == "30m,24h,72h"
    assert row["admission_ref"] is None
    assert row["baseline_probabilities"] is None
    assert row["final_probabilities"] is None
    assert row["error_code"] == "provider_timeout"
    assert row["score"] is None


def test_read_does_not_leave_pooled_connection_readonly(case: Case) -> None:
    query, engine, _, _, _, _ = case
    query.read("owner", "r")
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA query_only").scalar_one() == 0


def test_owner_denial_also_restores_connection(case: Case) -> None:
    query, engine, _, _, _, _ = case
    with pytest.raises(PermissionError):
        query.read("wrong", "r")
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA query_only").scalar_one() == 0


def test_score_error_preserves_report_and_exposes_reason(case: Case) -> None:
    query, engine, _, reports, scores, _ = case
    with Session(engine) as session:
        run = session.get(RunRecord, "r")
        assert run is not None
        run.artifact_id = "art"
        session.commit()
    def report(*args: str) -> dict[str, Any]:
        return saved_report()
    reports.read = report
    def unavailable(*args: str) -> NoReturn:
        raise ValueError("perpetual_forecast_result_original_unavailable")
    scores.read = unavailable
    row = query.read("owner", "r")
    assert row["final_probabilities"] == PROBS
    assert row["score"] is None
    assert row["score_error"] == "perpetual_forecast_result_original_unavailable"


def test_report_error_keeps_row_and_does_not_invent_final(case: Case) -> None:
    query, engine, _, reports, _, _ = case
    with Session(engine) as session:
        run = session.get(RunRecord, "r")
        assert run is not None
        run.artifact_id = "art"
        session.commit()
    def unavailable(*args: str) -> NoReturn:
        raise ValueError("archived_original_missing")
    reports.read = unavailable
    row = query.read("owner", "r")
    assert row["final_probabilities"] is None
    assert row["report_error"] == "archived_original_missing"
    assert row["baseline_probabilities"] == PROBS


def test_route_requires_owner_and_only_supports_get() -> None:
    routes = importlib.import_module("apps.hub_api.perpetual_analysis_routes")
    app = FastAPI()
    def no_owner(*args: Any) -> NoReturn:
        raise HTTPException(401, "owner_required")
    def anonymous_query(*args: str) -> NoReturn:
        pytest.fail("anonymous query")
    app.include_router(routes.perpetual_analysis_router(
        SimpleNamespace(read=anonymous_query), owner=no_owner))
    with TestClient(app) as client:
        assert client.get("/research/analysis/r").status_code == 401
        assert client.post("/research/analysis/r").status_code == 405


def test_metadata_only_retains_scope_and_prior_without_reading_report(case: Case) -> None:
    query, engine, admission, _, _, statements = case
    with Session(engine) as session:
        run = session.get(RunRecord, "r")
        assert run is not None
        run.artifact_id = "art"
        session.commit()
    statements.clear()
    row = query.read("owner", "r", metadata_only=True)
    assert row["read_scope"] == "metadata_only"
    assert row["partition"] == admission["partition"]
    assert row["instrument_id"] == "okx:BTC-USDT-SWAP"
    assert row["horizon"] == "4h" and row["run_status"] == "failed"
    assert row["admission_ref"] == {"ref": "original", "hash": "a" * 64}
    assert row["baseline_probabilities"] == PROBS
    for key in ("final_probabilities", "action", "reason",
                "valid_until", "published_at", "forecast_as_of", "forecast_window_start",
                "forecast_window_end", "publication_status", "score", "report_error",
                "score_error"):
        assert row[key] is None
    assert "positioning" not in row
    assert not any(sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
                   for sql in statements)
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA query_only").scalar_one() == 0
    with pytest.raises(PermissionError):
        query.read("wrong", "r", metadata_only=True)


def test_route_metadata_is_explicit_owner_only_and_default_remains_full(case: Case) -> None:
    query, _, _, _, _, _ = case
    routes = importlib.import_module("apps.hub_api.perpetual_analysis_routes")
    app = FastAPI()
    def owner(request: Any, response: Any, mutation: bool) -> str:
        return request.headers.get("X-Fixture-Owner", "owner")
    app.include_router(routes.perpetual_analysis_router(query, owner=owner))
    with TestClient(app) as client:
        response = client.get("/research/analysis/r?read_scope=metadata_only")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["read_scope"] == "metadata_only"
        assert response.json()["baseline_probabilities"] == PROBS
        assert client.get("/research/analysis/r").json()["baseline_probabilities"] == PROBS
        assert client.get("/research/analysis/r?read_scope=metadata_only",
                          headers={"X-Fixture-Owner": "wrong"}).status_code == 403
        assert client.post("/research/analysis/r?read_scope=metadata_only").status_code == 405
        assert client.get("/research/analysis/r?read_scope=unknown").status_code == 422
