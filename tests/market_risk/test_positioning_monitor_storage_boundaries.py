"""SQLite contention, expiry and cleanup behavior against the real kernel APIs."""

from __future__ import annotations

import importlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from packages.kernel.decision_hub_kernel.persistence.db import Database, OutboxRecord
from packages.kernel.decision_hub_kernel.persistence.risk_records import (
    RiskAlertRecord,
    RiskConditionEvaluationRecord,
    RiskMonitorPlanRecord,
)

NOW = datetime(2026, 11, 1, tzinfo=UTC)


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DECISION_HUB_DATA_DIR", str(tmp_path / "private-data"))
    monitor = importlib.import_module(
        "packages.kernel.decision_hub_kernel.application.positioning_risk_monitor"
    )
    ports = importlib.import_module("packages.kernel.decision_hub_kernel.ports.positioning_risk")
    db = Database("sqlite+pysqlite:///" + (tmp_path / "private.sqlite3").as_posix())
    db.create_all()
    clock = [NOW]
    service = monitor.PositioningRiskMonitorService(db, clock=lambda: clock[0])
    yield SimpleNamespace(
        db=db, clock=clock, service=service, monitor=monitor, ports=ports, monkeypatch=monkeypatch
    )
    db.engine.dispose()


def claim(env, name="crowding.long.high"):
    rule = env.ports.PositioningRiskConditionV1(
        scope_id="positioning:BTCUSDT",
        rule_id=name,
        threshold=0.8,
        confirmation_count=1,
        cooldown_seconds=0,
    )
    plan = env.service.ensure_plan(rule)
    value = env.service.claim(plan)
    assert value is not None
    return value


def sample(env, value, age=0, **overrides):
    at = value.as_of - timedelta(seconds=age)
    fields = dict(
        scope_id=value.rule.scope_id,
        as_of=value.as_of,
        data_as_of=at,
        source_times={"binance": at, "okx": at},
        long_crowding=0.95,
        short_crowding=0.2,
        state="A",
        validated_states=("A",),
        features={},
        input_ref="fixture://boundary-original",
        input_hash="a" * 64,
    )
    return env.ports.PositioningRiskInputV1.model_validate(fields | overrides)


def advance_after_begin(env, seconds):
    original = env.monitor._writer

    def writer(session):
        original(session)
        env.clock[0] += timedelta(seconds=seconds)

    env.monkeypatch.setattr(env.monitor, "_writer", writer)


def counts(env):
    with env.db.session() as session:
        return tuple(
            session.query(model).count()
            for model in (RiskConditionEvaluationRecord, RiskAlertRecord, OutboxRecord)
        )


def test_claim_asof_and_lease_start_after_successful_writer(env):
    rule = env.ports.PositioningRiskConditionV1(
        scope_id="positioning:BTCUSDT", rule_id="data.stale", threshold=0.8
    )
    plan = env.service.ensure_plan(rule)
    advance_after_begin(env, 2)
    value = env.service.claim(plan)
    assert value is not None
    assert value.as_of == NOW + timedelta(seconds=2)
    with env.db.session() as session:
        row = session.get(RiskMonitorPlanRecord, plan)
        assert row is not None
        assert row.lease_expires_at.replace(tzinfo=UTC) == value.as_of + timedelta(
            seconds=env.service.lease_seconds
        )


def test_complete_rejects_lease_89_99_to_90_01_during_begin(env):
    value = claim(env)
    payload = sample(env, value)
    env.clock[0] = NOW + timedelta(seconds=89.99)
    advance_after_begin(env, 0.02)
    assert env.service.complete(value, payload) is False
    assert counts(env) == (0, 0, 0)


def test_direction_does_not_keep_fresh_899_when_begin_completes_at_901(env):
    value = claim(env)
    payload = sample(env, value, age=899)
    advance_after_begin(env, 2)
    assert env.service.complete(value, payload)
    with env.db.session() as session:
        row = session.query(RiskConditionEvaluationRecord).one()
        assert row.truth_state == "unknown" and row.reason == "positioning_sources_stale"
    assert counts(env) == (1, 0, 0)


def test_data_stale_records_true_after_899_to_901_not_skipped(env):
    value = claim(env, "data.stale")
    payload = sample(env, value, age=899)
    advance_after_begin(env, 2)
    assert env.service.complete(value, payload)
    with env.db.session() as session:
        row = session.query(RiskConditionEvaluationRecord).one()
        assert row.truth_state == "true"
    assert counts(env) == (1, 1, 1)


def test_original_plan_expiry_rechecked_after_begin(env):
    value = claim(env)
    payload = sample(env, value)
    with env.db.session() as session:
        row = session.get(RiskMonitorPlanRecord, value.plan_id)
        assert row is not None
        row.expires_at = NOW + timedelta(seconds=1)
    advance_after_begin(env, 2)
    assert env.service.complete(value, payload) is False
    assert counts(env) == (0, 0, 0)


@pytest.mark.parametrize(
    "field,new_value", [("lease_owner", "different-owner"), ("lease_generation", 100)]
)
def test_original_owner_generation_cas_unchanged(env, field, new_value):
    value = claim(env)
    with env.db.session() as session:
        row = session.get(RiskMonitorPlanRecord, value.plan_id)
        assert row is not None
        setattr(row, field, new_value)
    assert env.service.complete(value, sample(env, value)) is False
    assert counts(env) == (0, 0, 0)


def test_future_source_remains_error_without_faking_cutoff(env):
    value = claim(env)
    future = NOW + timedelta(seconds=1)
    assert env.service.complete(
        value, sample(env, value, source_times={"binance": future, "okx": future})
    )
    with env.db.session() as session:
        row = session.query(RiskConditionEvaluationRecord).one()
        assert row.truth_state == "error" and row.reason == "positioning_input_future_time"
    assert counts(env) == (1, 0, 0)


def test_last_writer_regression_keeps_unknown_and_no_alert(env):
    value = claim(env)
    with env.db.session() as session:
        row = session.get(RiskMonitorPlanRecord, value.plan_id)
        assert row is not None
        row.last_data_as_of = NOW + timedelta(seconds=1)
    assert env.service.complete(value, sample(env, value))
    with env.db.session() as session:
        row = session.query(RiskConditionEvaluationRecord).one()
        assert row.truth_state == "unknown" and row.reason == "positioning_input_time_regressed"
    assert counts(env) == (1, 0, 0)


def test_complete_idempotence_and_outbox_atomicity_survive_timing_fix(env):
    value = claim(env)
    payload = sample(env, value)
    assert env.service.complete(value, payload)
    assert env.service.complete(value, payload) is False
    assert counts(env) == (1, 1, 1)
    with env.db.session() as session:
        alert = session.query(RiskAlertRecord).one()
        outbox = session.query(OutboxRecord).one()
        assert outbox.subject_kind == "risk_alert" and outbox.subject_id == alert.alert_id


def test_falsey_callable_writer_is_not_replaced_by_default(env):
    calls = []

    class Writer:
        def __bool__(self):
            return False

        def __call__(self, session):
            calls.append(1)
            env.monitor._writer(session)

    rule = env.ports.PositioningRiskConditionV1(
        scope_id="positioning:BTCUSDT", rule_id="data.stale", threshold=0.8
    )
    assert env.service.ensure_plan(rule, writer=Writer())
    assert calls == [1]


@pytest.mark.parametrize("operation", ["ensure", "claim", "complete"])
def test_validated_writer_capture_is_business_now_without_second_clock(env, operation):
    rule = env.ports.PositioningRiskConditionV1(
        scope_id="positioning:BTCUSDT", rule_id="data.stale", threshold=0.8
    )
    plan = env.service.ensure_plan(rule)
    value = env.service.claim(plan) if operation == "complete" else None
    payload = sample(env, value) if value is not None else None
    original = env.monitor._writer
    validated = NOW + timedelta(seconds=10)

    def forbidden_clock():
        raise AssertionError("No unguarded second business clock read")

    def writer(session):
        original(session)
        return validated

    env.service.clock = forbidden_clock
    if operation == "ensure":
        assert env.service.ensure_plan(rule, writer=writer) == plan
    elif operation == "claim":
        result = env.service.claim(plan, writer=writer)
        assert result is not None
        assert result.as_of == validated
    else:
        assert value is not None and payload is not None
        assert env.service.complete(value, payload, writer=writer)
        with env.db.session() as session:
            row = session.query(RiskConditionEvaluationRecord).one()
            assert row.evaluated_at.replace(tzinfo=UTC) == validated
