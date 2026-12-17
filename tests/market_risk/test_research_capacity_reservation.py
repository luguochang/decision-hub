"""Constructed private SQLite controls; no Provider or real scheduled child claim."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from packages.kernel.decision_hub_kernel.application import review_schedule
from packages.kernel.decision_hub_kernel.application.research_tracking import (
    research_admission_guard_in_session,
)
from packages.kernel.decision_hub_kernel.persistence.db import (
    Database,
    DshSessionLinkRecord,
    ReviewScheduleRecord,
    RunEventRecord,
    RunRecord,
)

NOW = datetime(2026, 10, 8, 12, 0, tzinfo=UTC)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("DECISION_HUB_DATA_DIR", str(tmp_path / "data"))
    database = Database(f"sqlite+pysqlite:///{tmp_path / 'reservation.sqlite3'}")
    database.create_all()
    try:
        yield database
    finally:
        database.engine.dispose()


def seed(db, ordinary=0, scheduled=0):
    with db.session() as session:
        for origin, count in (("automatic", ordinary), ("scheduled_recheck", scheduled)):
            for number in range(count):
                at = NOW - timedelta(hours=3) + timedelta(seconds=number)
                session.add(
                    RunRecord(
                        run_id=f"controlled-{origin}-{number}",
                        event_id="controlled-event",
                        admission_origin=origin,
                        strategy_version="research.v1",
                        status="failed",
                        runtime_version="synthetic-no-runtime",
                        created_at=at,
                        updated_at=at,
                        finished_at=at,
                        error_code="controlled_failed_after_dispatch",
                        cost_usd=None,
                    )
                )


def guard(db, origin="automatic", at=NOW, **kwargs):
    with db.session() as session:
        session.execute(text("BEGIN IMMEDIATE"))
        return research_admission_guard_in_session(
            session, study_id="controlled-study", now=at, admission_origin=origin, **kwargs
        )


def test_failed_ordinary_runs_reserve_six_without_refund(db):
    seed(db, ordinary=5)
    assert guard(db).reason_code is None
    with db.session() as session:
        at = NOW - timedelta(hours=2)
        session.add(
            RunRecord(
                run_id="controlled-sixth",
                event_id="controlled-event",
                admission_origin="automatic",
                strategy_version="research.v1",
                status="failed",
                created_at=at,
                updated_at=at,
            )
        )
    refused = guard(db)
    assert refused.reason_code == "research_admission_budget_exhausted"
    assert refused.details["daily_count"] == refused.details["ordinary_daily_count"] == 6
    assert refused.details["ordinary_daily_limit"] == refused.details["reserved_review_slots"] == 6
    assert refused.details["budget_blockers"] == "ordinary_daily"
    assert guard(db, "scheduled_recheck").reason_code is None
    with db.session() as session:
        assert session.query(RunRecord).filter_by(status="failed").count() == 6


def test_reviews_use_remaining_total_but_cannot_exceed_twelve(db):
    seed(db, ordinary=6, scheduled=5)
    assert guard(db, "scheduled_recheck").reason_code is None
    with db.session() as session:
        at = NOW - timedelta(hours=2)
        session.add(
            RunRecord(
                run_id="controlled-twelfth",
                event_id="controlled-event",
                admission_origin="scheduled_recheck",
                strategy_version="research.v1",
                status="degraded",
                created_at=at,
                updated_at=at,
            )
        )
    refused = guard(db, "scheduled_recheck")
    assert refused.reason_code == "research_admission_budget_exhausted"
    assert refused.details["daily_count"] == 12
    assert refused.details["scheduled_recheck_daily_count"] == 6
    assert refused.details["budget_blockers"] == "global_daily"
    # Reserving six is a minimum protected space, not a separate review cap.
    with db.session() as session:
        session.query(RunRecord).filter_by(admission_origin="automatic").update(
            {"admission_origin": "scheduled_recheck"}
        )
    assert guard(db, "scheduled_recheck").reason_code == "research_admission_budget_exhausted"


def test_manual_bypasses_only_quota_and_keeps_active_host_gates(db):
    seed(db, ordinary=6)
    assert guard(db, "manual").reason_code is None
    with db.session() as session:
        row = session.get(RunRecord, "controlled-automatic-0")
        row.study_id, row.status = "controlled-study", "running"
    assert guard(db, "manual").reason_code == "study_research_active"
    with db.session() as session:
        session.get(RunRecord, "controlled-automatic-0").status = "failed"
        session.add(
            DshSessionLinkRecord(
                run_id="controlled-automatic-0",
                dsh_session_id="controlled-unsettled",
                request_hash="a" * 64,
                state="running",
                upstream_identity_json="{}",
                plugin_build_hash="b" * 64,
                generation=1,
                created_at=NOW,
                updated_at=NOW,
                deadline_at=NOW + timedelta(minutes=1),
            )
        )
    assert guard(db, "scheduled_recheck").reason_code == "study_host_terminal_unknown"
    assert guard(db, "manual").reason_code == "study_host_terminal_unknown"


def test_hour_two_and_lower_configuration_still_bind_reviews(db):
    seed(db, ordinary=2)
    with db.session() as session:
        for row in session.query(RunRecord):
            row.study_id = "controlled-study"
            row.created_at = NOW - timedelta(minutes=20)
    refused = guard(db, "scheduled_recheck")
    assert refused.details["budget_blockers"] == "study_hour"
    assert refused.reason_code == "research_admission_budget_exhausted"
    assert guard(db, "manual").reason_code is None
    assert guard(db, "scheduled_recheck", max_daily_research=2).reason_code is not None
    assert guard(db, "scheduled_recheck", max_daily_research=99).details["daily_limit"] == 12


def test_known_next_check_preserves_exact_rolling_boundary(db):
    seed(db, ordinary=6)
    oldest = NOW - timedelta(hours=23)
    with db.session() as session:
        session.get(RunRecord, "controlled-automatic-0").created_at = oldest
    refused = guard(db)
    release = oldest + timedelta(days=1)
    assert datetime.fromisoformat(refused.details["next_capacity_check_at"]) == (
        release + timedelta(microseconds=1)
    )
    assert guard(db, at=release).reason_code is not None
    assert guard(db, at=release + timedelta(microseconds=1)).reason_code is None


def test_two_physical_writers_cannot_take_the_same_sixth_ordinary_space(db):
    seed(db, ordinary=5)
    barrier = Barrier(2)

    def request(number):
        barrier.wait()
        with db.session() as session:
            session.execute(text("BEGIN IMMEDIATE"))
            result = research_admission_guard_in_session(
                session, study_id="controlled-study", now=NOW
            )
            if result.reason_code is None:
                session.add(
                    RunRecord(
                        run_id=f"controlled-contender-{number}",
                        event_id="controlled-event",
                        strategy_version="research.v1",
                        admission_origin="automatic",
                        status="failed",
                        created_at=NOW,
                        updated_at=NOW,
                    )
                )
                session.flush()
                return True
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(request, range(2))) == 1
    assert guard(db).details["ordinary_daily_count"] == 6


def scheduled_fixture(db, monkeypatch, ordinary, scheduled=0, old_failure=None):
    """Synthetic authority seam; it does not prove a real parent report's qualification."""
    seed(db, ordinary=ordinary, scheduled=scheduled)
    with db.session() as session:
        session.add(
            RunRecord(
                run_id="controlled-parent",
                event_id="controlled-event",
                study_id="controlled-study",
                admission_origin="manual",
                strategy_version="research.v1",
                status="completed",
                created_at=NOW - timedelta(minutes=5),
                updated_at=NOW - timedelta(minutes=5),
            )
        )
        session.add(
            ReviewScheduleRecord(
                review_plan_id="controlled-plan",
                parent_run_id="controlled-parent",
                horizon="30m",
                trigger_type="next_review",
                trigger_ref="controlled-trigger",
                trigger_hash="a" * 64,
                trigger_at=NOW,
                status="planned",
                failure_code=old_failure,
                created_at=NOW,
                updated_at=NOW,
            )
        )

    def basis(session, **_kwargs):
        return SimpleNamespace(
            run=session.get(RunRecord, "controlled-parent"),
            result=SimpleNamespace(
                horizons=[SimpleNamespace(horizon="30m", expires_at=NOW + timedelta(minutes=30))]
            ),
        )

    monkeypatch.setattr(review_schedule, "tracking_basis_in_session", basis)
    return review_schedule.ReviewScheduleService(db, clock=lambda: NOW)


def test_real_scheduler_caller_uses_review_origin_and_same_plan_once(db, monkeypatch):
    service = scheduled_fixture(db, monkeypatch, ordinary=6)
    calls = []

    def create(event_id, **kwargs):
        calls.append(kwargs)
        assert kwargs["admission_origin"] == "scheduled_recheck"
        assert kwargs["parent_run_id"] == "controlled-parent"
        assert kwargs["session"].in_transaction()
        return "controlled-child", True

    monkeypatch.setattr(service.runs, "create", create)
    first = service._admit_due(NOW)
    assert len(first) == 1 and first[0].child_run_id == "controlled-child"
    assert service._admit_due(NOW) == () and len(calls) == 1
    assert calls[0]["idempotency_key"] == "research-review-plan:controlled-plan"


def test_prior_same_budget_code_records_new_policy_once_then_expires_without_child(db, monkeypatch):
    service = scheduled_fixture(
        db, monkeypatch, ordinary=6, scheduled=6, old_failure="research_admission_budget_exhausted"
    )
    with db.session() as session:
        session.add(
            RunEventRecord(
                run_id="controlled-parent",
                sequence_no=1,
                event_type="research.scheduled_recheck.deferred",
                occurred_at=NOW,
                payload_json=json.dumps(
                    {
                        "review_plan_id": "controlled-plan",
                        "reason_code": "research_admission_budget_exhausted",
                    }
                ),
            )
        )
    monkeypatch.setattr(service.runs, "create", lambda *_a, **_kw: pytest.fail("must not create"))
    assert service._admit_due(NOW) == service._admit_due(NOW) == ()
    with db.session() as session:
        events = session.query(RunEventRecord).order_by(RunEventRecord.sequence_no).all()
        assert len(events) == 2
        new = json.loads(events[-1].payload_json)
        assert new["policy_version"] == "research-admission-reservation.v1"
        assert new["daily_count"] == 12 and new["ordinary_daily_limit"] == 6
        assert new["budget_blockers"] == "global_daily"
        plan = session.get(ReviewScheduleRecord, "controlled-plan")
        assert plan.status == "planned" and plan.child_run_id is None
    assert service._admit_due(NOW + timedelta(minutes=30)) == ()
    with db.session() as session:
        plan = session.get(ReviewScheduleRecord, "controlled-plan")
        assert plan.status == "skipped" and plan.failure_code == "research_review_window_expired"
        assert plan.child_run_id is None and session.query(RunRecord).count() == 13
