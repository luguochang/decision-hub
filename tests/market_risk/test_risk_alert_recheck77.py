"""Constructed controls on isolated SQLite; no production or prediction claim."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from packages.kernel.decision_hub_kernel.application.risk_alert_recheck import (
    KIND, RecheckAdmissionBlocked, RiskAlertRecheckService, _native,
)
from packages.kernel.decision_hub_kernel.application.risk_monitor import RiskMonitorService
from packages.kernel.decision_hub_kernel.application.risk_research_admission import (
    RiskResearchAdmissionService, _trigger_admission_origin,
)
from packages.kernel.decision_hub_kernel.persistence.db import Database, ProductCommandRecord, RunRecord
from packages.kernel.decision_hub_kernel.persistence.risk_records import RiskAlertRecord
from packages.kernel.decision_hub_kernel.persistence.risk_research_records import (
    RiskResearchRequestRecord, RiskResearchTriggerRecord,
)
from packages.kernel.decision_hub_kernel.ports.risk_alert_recheck import RiskAlertRecheckCommand
from tests.market_risk.test_risk_monitor import rule, sample


@pytest.fixture
def runtime(tmp_path):
    db = Database(f"sqlite+pysqlite:///{tmp_path / 'constructed-recheck.sqlite'}")
    db.create_all()
    clock = [datetime(2026, 10, 8, tzinfo=UTC)]
    monitor = RiskMonitorService(db, clock=lambda: clock[0])
    plan = monitor.ensure_plan(rule())

    def tick(value):
        claim = monitor.claim(plan)
        assert claim is not None
        assert monitor.complete(claim, sample(clock[0], value, input_ref="control://constructed-recheck"))

    tick("-0.016")
    bridge = RiskResearchAdmissionService(db, enabled=True, clock=lambda: clock[0])
    bridge.discover()
    with db.session() as session:
        alert_id = session.scalar(select(RiskAlertRecord.alert_id))
        old_id = session.scalar(select(RiskResearchRequestRecord.request_id))
    for delay in (0, 60, 120):
        clock[0] += timedelta(seconds=delay)
        if delay:
            tick("0.001")
        claim = bridge._claim()
        assert claim[0] == old_id
        bridge._failure(claim[0], claim[2], ValueError("research_admission_budget_exhausted"))
    rechecks = RiskAlertRecheckService(bridge)
    with db.session() as session:
        originals = {
            "alert": _native(session.get(RiskAlertRecord, alert_id)),
            "request": _native(session.get(RiskResearchRequestRecord, old_id)),
            "trigger": _native(session.get(RiskResearchTriggerRecord, f"risk_alert:{alert_id}")),
        }
    yield db, clock, bridge, rechecks, alert_id, originals
    db.engine.dispose()


def command(rechecks, alert_id, key="recheck-one"):
    state = rechecks.conditions(alert_id)
    assert state.eligible
    return RiskAlertRecheckCommand(request_id=key, expected_head_hash=state.head_hash)


def assert_old_unchanged(db, alert_id, originals):
    with db.session() as session:
        assert _native(session.get(RiskAlertRecord, alert_id)) == originals["alert"]
        assert _native(session.get(RiskResearchRequestRecord, originals["request"]["request_id"])) == originals["request"]
        assert _native(session.get(RiskResearchTriggerRecord, f"risk_alert:{alert_id}")) == originals["trigger"]


def test_permanent_receipt_same_key_and_two_keys_race_accept_only_once(runtime):
    db, clock, bridge, rechecks, alert_id, originals = runtime
    first = command(rechecks, alert_id)
    second = first.model_copy(update={"request_id": "recheck-two"})

    def accept(body):
        try:
            return rechecks.accept(alert_id, "owner", body)
        except ValueError as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(accept, [first, second]))
    accepted = [item for item in outcomes if not isinstance(item, str)]
    assert len(accepted) == 1
    receipt = accepted[0]
    saved = first if receipt.request_id == first.request_id else second
    assert rechecks.accept(alert_id, "owner", saved) == receipt
    assert rechecks.get_receipt(alert_id, "owner", saved) == receipt
    assert rechecks.conditions(alert_id).receipt == receipt
    assert receipt.original_resolved_at is not None
    assert receipt.mode == "historical_event_current_evidence"
    assert receipt.admission_origin == "automatic" and receipt.automatic_new_rounds is False
    with pytest.raises(ValueError, match="command_conflict"):
        rechecks.accept(alert_id, "other-owner", saved)
    with pytest.raises(ValueError, match="command_conflict"):
        rechecks.get_receipt(alert_id, "owner", saved.model_copy(update={"expected_head_hash": "a" * 64}))
    with db.session() as session:
        assert session.query(ProductCommandRecord).filter_by(kind=KIND).count() == 1
        assert session.query(RiskResearchRequestRecord).count() == 2
        assert session.query(RunRecord).count() == 0
    assert_old_unchanged(db, alert_id, originals)


def test_fresh_head_and_terminal_no_run_lease_budget_races_reject(runtime):
    db, clock, bridge, rechecks, alert_id, originals = runtime
    body = command(rechecks, alert_id)
    for changed in ({"run_id": "unknown-run"}, {"event_id": "unknown-event"},
                    {"lease_owner": "another-owner"}, {"attempts": 2},
                    {"error_code": "some_other_failure"}):
        with db.session() as session:
            old = session.get(RiskResearchRequestRecord, originals["request"]["request_id"])
            before = {k: getattr(old, k) for k in changed}
            for key, value in changed.items():
                setattr(old, key, value)
        with pytest.raises(ValueError):
            rechecks.accept(alert_id, "owner", body)
        with db.session() as session:
            old = session.get(RiskResearchRequestRecord, originals["request"]["request_id"])
            for key, value in before.items():
                setattr(old, key, value)
    # Real guard counts failed automatic Runs; their status cannot release quota.
    with db.session() as session:
        for i in range(6):
            session.add(RunRecord(run_id=f"constructed-budget-{i}", event_id=f"constructed-event-{i}",
                                  strategy_version="research.v1", admission_origin="automatic",
                                  status="failed", created_at=clock[0], updated_at=clock[0]))
    state = rechecks.conditions(alert_id)
    assert not state.eligible and state.reason_code == "research_admission_budget_exhausted"
    assert state.capacity["ordinary_daily_count"] == 6
    assert state.capacity["budget_blockers"] == "ordinary_daily"
    assert state.capacity["next_capacity_check_at"]
    with pytest.raises(ValueError, match="budget_exhausted"):
        rechecks.accept(alert_id, "owner", body)
    with db.session() as session:
        assert session.query(ProductCommandRecord).count() == 0
    assert_old_unchanged(db, alert_id, originals)


def test_separate_manual_intent_cannot_change_origin_and_three_attempts_have_traces(runtime):
    db, clock, bridge, rechecks, alert_id, originals = runtime
    receipt = rechecks.accept(alert_id, "owner", command(rechecks, alert_id))
    manual = bridge.stage("BTC-USDT", request_id="separate-owner", source_ref="owner-command:separate-owner", source={"owner_id": "owner"})
    assert manual["request_id"] != receipt.research_request_id
    with db.session() as session:
        row = session.get(RiskResearchRequestRecord, receipt.research_request_id)
        triggers = list(session.scalars(select(RiskResearchTriggerRecord).where(RiskResearchTriggerRecord.request_id == row.request_id)))
        assert _trigger_admission_origin(row, triggers, now=clock[0]) == "automatic"
        manual_trigger = session.get(RiskResearchTriggerRecord, "manual:separate-owner")
        with pytest.raises(ValueError, match="trigger_mixed"):
            _trigger_admission_origin(row, [*triggers, manual_trigger], now=clock[0])
        # Remove the isolated independent manual intent from this worker test.
        session.get(RiskResearchRequestRecord, manual["request_id"]).status = "failed"
    details = {"ordinary_daily_count": 6, "ordinary_daily_limit": 6,
               "budget_blockers": "ordinary_daily", "next_capacity_check_at": (clock[0] + timedelta(days=1)).isoformat()}
    for delay in (0, 60, 120):
        clock[0] += timedelta(seconds=delay)
        claim = bridge._claim()
        assert claim[0] == receipt.research_request_id
        bridge._failure(claim[0], claim[2], RecheckAdmissionBlocked("research_admission_budget_exhausted", details))
    assert bridge._claim() is None
    state = rechecks.conditions(alert_id)
    assert state.research_request["status"] == "failed" and state.research_request["attempts"] == 3
    assert [t["event"] for t in state.timeline] == ["claimed", "budget_blocked"] * 3
    assert all(t["capacity"] == details for t in state.timeline if t["event"] == "budget_blocked")
    assert rechecks.get_receipt(alert_id, "owner", command_body := RiskAlertRecheckCommand(request_id=receipt.request_id, expected_head_hash=receipt.original_head_hash)) == receipt
    assert rechecks.accept(alert_id, "owner", command_body) == receipt
    with pytest.raises(ValueError, match="already_accepted"):
        rechecks.accept(alert_id, "owner", command_body.model_copy(update={"request_id": "forbidden-fourth-round"}))
    assert_old_unchanged(db, alert_id, originals)


def test_owner_header_api_and_missing_original_receipt_are_read_only(runtime):
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient
    from apps.hub_api.risk_research_routes import risk_research_router

    db, clock, bridge, rechecks, alert_id, originals = runtime

    def owner(value):
        if value != "owner":
            raise HTTPException(403, "owner_identity_required")
        return value

    app = FastAPI()
    app.include_router(risk_research_router(bridge, owner))
    path = f"/v1/risk/alerts/{alert_id}/research-recheck"
    body = command(rechecks, alert_id)
    headers = {"X-Owner-Id": "owner", "Idempotency-Key": body.request_id}
    with TestClient(app) as client:
        assert client.get(path).status_code == 200
        assert client.get(f"{path}/commands/{body.request_id}", params={"expected_head_hash": body.expected_head_hash}, headers=headers).status_code == 404
        assert client.post(path, json=body.model_dump()).status_code == 403
        assert client.post(path, json=body.model_dump(), headers={**headers, "Idempotency-Key": "wrong"}).status_code == 400
        original = client.post(path, json=body.model_dump(), headers=headers)
        assert original.status_code == 200
        assert client.post(path, json=body.model_dump(), headers=headers).json() == original.json()
        assert client.get(f"{path}/commands/{body.request_id}", params={"expected_head_hash": body.expected_head_hash}, headers=headers).json() == original.json()
        assert client.get(f"{path}/commands/{body.request_id}", params={"expected_head_hash": "a" * 64}, headers=headers).status_code == 409
        assert client.get(path).json()["receipt"] == original.json()
    with db.session() as session:
        assert session.query(RunRecord).count() == 0
    assert_old_unchanged(db, alert_id, originals)


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    from tests.market_risk.test_risk_research_admission import prepared as risk_prepared

    yield from risk_prepared.__wrapped__(tmp_path, monkeypatch)


@pytest.mark.asyncio
async def test_recheck_uses_normal_preparer_writer_and_exact_frozen_spot_proof(prepared):
    """Normal gate wiring with synthetic captures; no actual model submission."""
    import asyncio
    from tests.market_risk.test_risk_research_admission import service
    from packages.kernel.decision_hub_kernel.application.research_run_scope import read_run_spot_admission_in_session
    from packages.kernel.decision_hub_kernel.persistence.db import ObservationRecord

    db, clock, *_ = prepared
    monitor = RiskMonitorService(db, clock=lambda: clock[0])
    plan = monitor.ensure_plan(rule())
    claim = monitor.claim(plan)
    assert monitor.complete(claim, sample(clock[0], input_ref="control://constructed-prepared-recheck"))
    old_bridge = RiskResearchAdmissionService(db, enabled=True, clock=lambda: clock[0])
    old_bridge.discover()
    with db.session() as session:
        alert_id = session.scalar(select(RiskAlertRecord.alert_id))
    for delay in (0, 60, 120):
        clock[0] += timedelta(seconds=delay)
        if delay:
            claim = monitor.claim(plan)
            assert monitor.complete(claim, sample(clock[0], "0.001", input_ref="control://constructed-prepared-recheck"))
        claim = old_bridge._claim()
        old_bridge._failure(claim[0], claim[2], ValueError("research_admission_budget_exhausted"))
    bridge = await asyncio.to_thread(service, prepared)
    rechecks = RiskAlertRecheckService(bridge)
    receipt = rechecks.accept(alert_id, "owner", command(rechecks, alert_id))
    claim = bridge._claim()
    assert claim[0] == receipt.research_request_id
    await bridge.prepare_scope("BTC-USDT")
    assert bridge._fresh_preflight(claim[0], claim[2])
    assert bridge._admit(claim[0], claim[2])
    state = rechecks.conditions(alert_id)
    with db.session() as session:
        run = session.get(RunRecord, state.research_request["run_id"])
        assert run.admission_origin == "automatic" and run.priority == 50
        proof = read_run_spot_admission_in_session(session, run.run_id)
        assert proof.run_id == run.run_id and proof.scope.instrument == "BTC-USDT"
        observation = session.scalar(select(ObservationRecord).where(ObservationRecord.event_id == run.event_id))
        assert "不能作为原触发时点的预测、事前预警或回测成绩" in observation.text
    assert [t["event"] for t in state.timeline] == ["claimed", "queued"]
