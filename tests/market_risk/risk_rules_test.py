from __future__ import annotations

import hashlib
import importlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from packages.kernel.decision_hub_kernel.persistence.db import Database, OutboxRecord
from packages.kernel.decision_hub_kernel.persistence.risk_records import (
    RiskAlertRecord,
    RiskConditionEvaluationRecord,
)

NOW = datetime(2026, 11, 2, 12, tzinfo=UTC)


def api(name: str) -> Any:
    try:
        return importlib.import_module("packages.kernel.decision_hub_kernel." + name)
    except ModuleNotFoundError:
        pytest.fail("full v2 fact/protection risk contract and monitor entry are missing")


def sample(tmp_path: Path, at: datetime = NOW, **changes: Any) -> Any:
    fields: dict[str, Any] = dict(
        scope_id="positioning:BTCUSDT",
        as_of=at,
        data_as_of=at,
        source_times={"binance": at, "okx": at},
        features={"f3": 2.1, "f4": 0.95},
        long_crowding=0.94,
        short_crowding=0.2,
        state="A",
        validated_states=(),
        state_conditions={"A": "true", "B": "false", "C": "false", "D": "false"},
        liquidation_complete=False,
        liquidation_reference_hours=0,
        liquidation_long_1h=None,
        liquidation_short_1h=None,
        liquidation_percentile99=None,
        liquidation_reference={},
    )
    fields.update(changes)
    basis = {
        key: value.isoformat() if isinstance(value, datetime) else value
        for key, value in fields.items()
        if key not in {"as_of", "validated_states"}
    }
    basis["source_times"] = {
        key: value.isoformat() if value else None for key, value in fields["source_times"].items()
    }
    raw = json.dumps({"risk_basis": basis}, sort_keys=True, separators=(",", ":")).encode()
    path = tmp_path / (hashlib.sha256(raw).hexdigest() + ".json")
    path.write_bytes(raw)
    return api("ports.positioning_risk_v2").PositioningRiskInputV2(
        **fields, input_ref=str(path), input_hash=hashlib.sha256(raw).hexdigest()
    )


def rule(name: str = "crowding.long.high", **changes: Any) -> Any:
    return api("ports.positioning_risk_v2").PositioningRiskConditionV2(
        scope_id="positioning:BTCUSDT", rule_id=name, **changes
    )


def test_fact_truth_does_not_need_old_m1_protective_qualification(tmp_path: Path) -> None:
    evaluate = api("application.positioning_risk_v2").evaluate_full_condition
    assert evaluate(rule(), sample(tmp_path), now=NOW) == ("true", 0.94, None)


def test_unknown_c_is_not_hidden_by_known_d(tmp_path: Path) -> None:
    evaluate = api("application.positioning_risk_v2").evaluate_full_condition
    value = sample(tmp_path, state="D", state_conditions={"C": "unknown", "D": "true"})
    assert evaluate(rule("deleverage.done"), value, now=NOW)[0] == "unknown"


def test_unbound_risk_number_cannot_change_fact_truth(tmp_path: Path) -> None:
    evaluate = api("application.positioning_risk_v2").evaluate_full_condition
    value = sample(tmp_path).model_copy(update={"long_crowding": 0.99})
    assert evaluate(rule(), value, now=NOW) == (
        "error",
        None,
        "positioning_full_input_binding_mismatch",
    )


def test_cross_scope_reuse_of_equal_numeric_proof_is_rejected(tmp_path: Path) -> None:
    evaluate = api("application.positioning_risk_v2").evaluate_full_condition
    value = sample(tmp_path).model_copy(update={"scope_id": "positioning:ETHUSDT"})
    condition = api("ports.positioning_risk_v2").PositioningRiskConditionV2(
        scope_id="positioning:ETHUSDT", rule_id="crowding.long.high"
    )
    assert evaluate(condition, value, now=NOW) == (
        "error",
        None,
        "positioning_full_input_binding_mismatch",
    )


def test_stale_and_future_sources_still_have_original_rules(tmp_path: Path) -> None:
    evaluate = api("application.positioning_risk_v2").evaluate_full_condition
    value = sample(tmp_path, source_times={"binance": NOW - timedelta(minutes=16), "okx": NOW})
    assert evaluate(rule(), value, now=NOW)[0] == "unknown"
    assert evaluate(rule("data.stale"), value, now=NOW) == ("true", 1.0, None)
    future = sample(tmp_path, source_times={"binance": NOW + timedelta(microseconds=1)})
    assert evaluate(rule(), future, now=NOW)[0] == "error"


def test_liquidation_ready_numbers_without_reference_are_unknown(tmp_path: Path) -> None:
    evaluate = api("application.positioning_risk_v2").evaluate_full_condition
    value = sample(
        tmp_path,
        liquidation_complete=True,
        liquidation_reference_hours=168,
        liquidation_long_1h=200.0,
        liquidation_short_1h=20.0,
        liquidation_percentile99=100.0,
    )
    assert evaluate(rule("liquidation.spike"), value, now=NOW)[0] == "unknown"


def test_c_priority_does_not_hold_an_unselected_b_episode(tmp_path: Path) -> None:
    evaluate = api("application.positioning_risk_v2").evaluate_full_condition
    value = sample(
        tmp_path,
        state="C",
        short_crowding=0.95,
        features={"funding": -0.001},
        state_conditions={"B": "true", "C": "true"},
    )
    assert evaluate(rule("crowding.short.high"), value, now=NOW)[0] == "false"


def test_real_monitor_entry_creates_one_fact_alert_and_no_action(tmp_path: Path) -> None:
    db = Database("sqlite+pysqlite:///" + str(tmp_path / "risk.sqlite3"))
    db.create_all()
    at = [NOW]
    service = api("application.positioning_risk_monitor").PositioningRiskMonitorService(
        db, clock=lambda: at[0]
    )
    try:
        plan = service.ensure_plan(rule())
        for _ in range(2):
            claim = service.claim(plan)
            assert claim is not None
            assert service.complete(claim, sample(tmp_path, at[0]))
            at[0] += timedelta(minutes=5)
        with db.session() as session:
            alert = session.query(RiskAlertRecord).one()
            body = json.loads(alert.payload_json)
            assert alert.rule_version == "positioning.crowding.long.high.v2"
            assert alert.alarm_kind == "positioning_observation"
            assert body["protection"]["message"] is None
            assert body["protection"]["status"] == "not_qualified"
            assert body["financial_qualified"] is False
            assert body["execution_authorized"] is False
            assert all(word not in body["message"] for word in ("降杠杆", "止盈", "开仓", "止损"))
            assert session.query(OutboxRecord).count() == 1
            assert {row.truth_state for row in session.query(RiskConditionEvaluationRecord)} == {
                "true"
            }
    finally:
        db.engine.dispose()


def test_v2_plan_is_independent_of_immutable_v1_plan(tmp_path: Path) -> None:
    db = Database("sqlite+pysqlite:///" + str(tmp_path / "plans.sqlite3"))
    db.create_all()
    service = api("application.positioning_risk_monitor").PositioningRiskMonitorService(db)
    old = api("ports.positioning_risk").PositioningRiskConditionV1(
        scope_id="positioning:BTCUSDT", rule_id="crowding.long.high"
    )
    try:
        assert service.ensure_plan(old) != service.ensure_plan(rule())
    finally:
        db.engine.dispose()


def test_v2_reversal_preserves_v1_episode_and_uses_one_new_episode(tmp_path: Path) -> None:
    db = Database("sqlite+pysqlite:///" + str(tmp_path / "reversal.sqlite3"))
    db.create_all()
    at = [NOW]
    service = api("application.positioning_risk_monitor").PositioningRiskMonitorService(
        db, clock=lambda: at[0]
    )
    old_ports = api("ports.positioning_risk")
    old_rule = old_ports.PositioningRiskConditionV1(
        scope_id="positioning:BTCUSDT", rule_id="crowding.long.high", confirmation_count=1
    )
    old_plan = service.ensure_plan(old_rule)
    old_claim = service.claim(old_plan)
    assert old_claim is not None
    old = sample(tmp_path).model_dump(
        exclude={"schema_version", "feature_semantics", "state_conditions", "liquidation_reference"}
    )
    old["validated_states"] = ("A",)
    assert service.complete(old_claim, old_ports.PositioningRiskInputV1(**old))
    try:
        left = service.ensure_plan(rule())
        for _ in range(2):
            claim = service.claim(left)
            assert claim is not None
            assert service.complete(claim, sample(tmp_path, at[0]))
            at[0] += timedelta(minutes=5)
        right = service.ensure_plan(rule("crowding.short.high"))
        claim = service.claim(right)
        assert claim is not None
        inverse = sample(
            tmp_path,
            at[0],
            state="B",
            long_crowding=0.2,
            short_crowding=0.95,
            state_conditions={"A": "false", "B": "true"},
        )
        assert service.complete(claim, inverse)
        with db.session() as session:
            alerts = session.query(RiskAlertRecord).all()
            assert len(alerts) == 3
            assert next(row for row in alerts if row.plan_id == old_plan).closed_at is None
            assert next(row for row in alerts if row.plan_id == left).closed_at is not None
            assert next(row for row in alerts if row.plan_id == right).closed_at is None
            assert session.query(OutboxRecord).count() == 3
    finally:
        db.engine.dispose()


@pytest.mark.parametrize(
    "field,value",
    [
        ("liquidation_percentile99", 1.0),
        ("liquidation_reference_hours", 999),
        ("liquidation_complete", True),
        ("liquidation_reference", {"reference_sha256": "a" * 64}),
    ],
)
def test_p99_coverage_and_references_are_in_the_hashed_basis(
    tmp_path: Path,
    field: str,
    value: Any,
) -> None:
    evaluate = api("application.positioning_risk_v2").evaluate_full_condition
    tampered = sample(tmp_path).model_copy(update={field: value})
    assert evaluate(rule("liquidation.spike"), tampered, now=NOW)[2] == (
        "positioning_full_input_binding_mismatch"
    )
