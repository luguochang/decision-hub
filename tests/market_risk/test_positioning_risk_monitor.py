from __future__ import annotations

import importlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from packages.kernel.decision_hub_kernel.application.risk_monitor import RiskMonitorService
from packages.kernel.decision_hub_kernel.persistence.db import Database, OutboxRecord
from packages.kernel.decision_hub_kernel.persistence.risk_records import (
    RiskAlertRecord,
    RiskConditionEvaluationRecord,
    RiskMonitorPlanRecord,
)


def modules():
    monitor = importlib.import_module(
        "packages.kernel.decision_hub_kernel.application.positioning_risk_monitor"
    )
    ports = importlib.import_module("packages.kernel.decision_hub_kernel.ports.positioning_risk")
    return monitor, ports


@pytest.fixture
def runtime(tmp_path: Path):
    monitor, ports = modules()
    database = Database(f"sqlite+pysqlite:///{tmp_path / 'positioning.sqlite3'}")
    database.create_all()
    clock = [datetime(2026, 11, 1, tzinfo=UTC)]
    service = monitor.PositioningRiskMonitorService(database, clock=lambda: clock[0])
    yield database, service, clock, ports
    database.engine.dispose()


def rule(ports, name="crowding.long.high", **overrides):
    return ports.PositioningRiskConditionV1(
        scope_id="positioning:BTCUSDT", rule_id=name, **overrides
    )


def sample(ports, now, **overrides):
    fields = dict(
        scope_id="positioning:BTCUSDT",
        as_of=now,
        data_as_of=now,
        source_times={"binance": now, "okx": now},
        long_crowding=0.94,
        short_crowding=0.4,
        state="A",
        features={"f3": 2.1, "f4": 0.95, "f1_24h_percentile": 0.8},
        validated_states=("A", "B", "C", "D"),
        input_ref="fixture://positioning-risk",
        input_hash="a" * 64,
    )
    return ports.PositioningRiskInputV1.model_validate({**fields, **overrides})


def commit(runtime, name="crowding.long.high", **overrides):
    _, service, clock, ports = runtime
    plan_id = service.ensure_plan(rule(ports, name))
    claim = service.claim(plan_id)
    assert claim is not None
    assert service.complete(claim, sample(ports, clock[0], **overrides))
    return plan_id


def test_distinct_evaluations_confirm_once_and_outbox_is_atomic(runtime):
    db, service, clock, ports = runtime
    plan = commit(runtime)
    with db.session() as session:
        assert session.query(RiskAlertRecord).count() == 0
    clock[0] += timedelta(minutes=5)
    claim = service.claim(plan)
    assert claim is not None
    assert service.complete(claim, sample(ports, clock[0]))
    assert not service.complete(claim, sample(ports, clock[0]))
    with db.session() as session:
        assert session.query(RiskAlertRecord).count() == 1
        assert session.query(OutboxRecord).count() == 1
        assert session.query(RiskConditionEvaluationRecord).count() == 2
        assert "降杠杆" in session.query(OutboxRecord).one().payload_json


def test_same_source_bar_does_not_satisfy_second_confirmation(runtime):
    db, _, clock, _ = runtime
    first = clock[0]
    commit(runtime)
    clock[0] += timedelta(minutes=5)
    commit(runtime, data_as_of=first)
    with db.session() as session:
        assert session.query(RiskAlertRecord).count() == 0


def test_hysteresis_and_cooldown_prevent_repeated_alerts(runtime):
    db, _, clock, _ = runtime
    commit(runtime)
    clock[0] += timedelta(minutes=5)
    commit(runtime)
    for value in (0.84, 0.86, 0.79, 0.96, 0.97):
        clock[0] += timedelta(minutes=5)
        commit(runtime, long_crowding=value)
    with db.session() as session:
        assert session.query(RiskAlertRecord).count() == 1
    clock[0] += timedelta(hours=2)
    commit(runtime)
    with db.session() as session:
        assert session.query(RiskAlertRecord).count() == 2


def test_direction_reversal_is_new_event_without_waiting_two_bars(runtime):
    db, _, clock, _ = runtime
    commit(runtime)
    clock[0] += timedelta(minutes=5)
    commit(runtime)
    clock[0] += timedelta(minutes=5)
    commit(runtime, "crowding.short.high", state="B", long_crowding=0.3, short_crowding=0.96)
    with db.session() as session:
        rows = session.query(RiskAlertRecord).all()
        assert len(rows) == 2
        assert sum(row.closed_at is None for row in rows) == 1


def test_unvalidated_states_are_unknown_and_stale_is_independent(runtime):
    db, _, clock, _ = runtime
    commit(runtime, validated_states=())
    clock[0] += timedelta(minutes=5)
    commit(runtime, validated_states=())
    with db.session() as session:
        assert session.query(RiskAlertRecord).count() == 0
        assert {r.truth_state for r in session.query(RiskConditionEvaluationRecord)} == {"unknown"}
    stale = {venue: clock[0] - timedelta(minutes=16) for venue in ("binance", "okx")}
    commit(runtime, "data.stale", validated_states=(), source_times=stale)
    with db.session() as session:
        assert session.query(RiskAlertRecord).count() == 1
        assert "数据" in session.query(RiskAlertRecord).one().payload_json


def test_mirror_inputs_produce_mirror_conditions(runtime):
    _, _, clock, ports = runtime
    monitor, _ = modules()
    left = monitor.evaluate_positioning_condition(
        rule(ports), sample(ports, clock[0]), now=clock[0]
    )
    right = monitor.evaluate_positioning_condition(
        rule(ports, "crowding.short.high"),
        sample(ports, clock[0], state="B", long_crowding=0.4, short_crowding=0.94),
        now=clock[0],
    )
    assert left[0:2] == right[0:2] == ("true", 0.94)


def test_stale_main_venue_blocks_direction_rules(runtime):
    _, _, clock, ports = runtime
    monitor, _ = modules()
    value = sample(
        ports, clock[0], source_times={"binance": clock[0], "okx": clock[0] - timedelta(minutes=16)}
    )
    assert monitor.evaluate_positioning_condition(rule(ports), value, now=clock[0])[0] == "unknown"


def test_missing_all_data_still_emits_stale_alert(runtime):
    db, _, _, _ = runtime
    commit(
        runtime,
        "data.stale",
        source_times={},
        data_as_of=None,
        state="unknown",
        long_crowding=None,
        short_crowding=None,
        validated_states=(),
    )
    with db.session() as session:
        assert session.query(RiskAlertRecord).count() == 1
        assert session.query(RiskConditionEvaluationRecord).one().truth_state == "true"


def test_liquidation_requires_seven_days_and_complete_current_coverage(runtime):
    _, _, clock, ports = runtime
    monitor, _ = modules()
    kwargs = dict(
        liquidation_long_1h=1000,
        liquidation_short_1h=0,
        liquidation_percentile99=900,
        liquidation_complete=True,
    )
    condition = rule(ports, "liquidation.spike")
    for hours, complete, expected in (
        (167, True, "unknown"),
        (168, False, "unknown"),
        (168, True, "true"),
    ):
        value = sample(
            ports,
            clock[0],
            **{**kwargs, "liquidation_complete": complete},
            liquidation_reference_hours=hours,
        )
        assert monitor.evaluate_positioning_condition(condition, value, now=clock[0])[0] == expected


def test_old_spot_service_never_claims_positioning_plan(runtime):
    db, service, clock, ports = runtime
    plan = service.ensure_plan(rule(ports))
    assert RiskMonitorService(db, clock=lambda: clock[0]).claim(plan) is None


def test_rule_change_requires_new_identity_and_wrong_input_is_recorded(runtime):
    db, service, clock, ports = runtime
    plan = service.ensure_plan(rule(ports))
    with pytest.raises(ValueError, match="version_conflict"):
        service.ensure_plan(rule(ports, threshold=0.9))
    claim = service.claim(plan)
    assert claim is not None
    assert service.complete(claim, sample(ports, clock[0], scope_id="positioning:ETHUSDT"))
    with db.session() as session:
        row = session.query(RiskConditionEvaluationRecord).one()
        assert row.truth_state == "error"
        assert session.query(RiskMonitorPlanRecord).one().lease_owner is None


def test_expired_claim_cannot_emit_alert(runtime):
    db, service, clock, ports = runtime
    plan = service.ensure_plan(rule(ports, confirmation_count=1))
    claim = service.claim(plan)
    assert claim is not None
    original = clock[0]
    clock[0] += timedelta(seconds=91)
    assert not service.complete(claim, sample(ports, original))
    with db.session() as session:
        assert session.query(RiskAlertRecord).count() == session.query(OutboxRecord).count() == 0
