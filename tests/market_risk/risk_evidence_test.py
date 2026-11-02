from __future__ import annotations

import hashlib
import importlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from packages.kernel.decision_hub_kernel.application.positioning_liquidation import (
    PositioningLiquidationAccumulator,
)
from packages.kernel.decision_hub_kernel.persistence.db import Database
from packages.kernel.decision_hub_kernel.persistence.risk_records import (
    RiskConditionEvaluationRecord,
)
from packages.kernel.decision_hub_kernel.ports.positioning import (
    PositioningMetric,
    PositioningSnapshotV1,
)
from packages.kernel.decision_hub_kernel.ports.positioning_risk import (
    PositioningRiskConditionV1,
    PositioningRiskInputV1,
)
from packages.provider_adapters.research.raw_capture import RawBodyArchive

NOW = datetime(2026, 11, 2, 12, tzinfo=UTC)


def api() -> Any:
    try:
        return importlib.import_module(
            "packages.kernel.decision_hub_kernel.application.positioning_liquidation_evidence"
        )
    except ModuleNotFoundError:
        pytest.fail("full C requires real contemporaneous liquidation evidence reader")


def snapshots(archive: RawBodyArchive, at: datetime, long: int) -> list[PositioningSnapshotV1]:
    digest, _ = archive.put(json.dumps({"fixture": True, "at": at.isoformat()}).encode())
    items: tuple[tuple[PositioningMetric, int], ...] = (("liq_long_1h", long), ("liq_short_1h", 20))
    return [
        PositioningSnapshotV1(
            symbol="BTCUSDT",
            venue="okx",
            metric=side,
            status="ok",
            value=Decimal(value),
            unit="USDT",
            period_end=at,
            fetched_at=at,
            source_url="https://example.test/liquidations",
            raw_sha256=digest,
            coverage_start=at - timedelta(hours=1),
            coverage_end=at,
        )
        for side, value in items
    ]


@pytest.fixture(scope="module")
def originals(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, Any]]:
    root = tmp_path_factory.mktemp("risk-evidence")
    archive = RawBodyArchive(root / "captures/raw")
    acc = PositioningLiquidationAccumulator(root / "liquidation", raw_archive=archive)
    for i in range(168):
        at = NOW - timedelta(hours=168 - i)
        acc.observe("BTCUSDT", snapshots(archive, at, 100), as_of=at)
    return root, acc.observe("BTCUSDT", snapshots(archive, NOW, 200), as_of=NOW)


def test_current_ready_spike_is_real_positive_evidence(
    originals: tuple[Path, dict[str, Any]],
) -> None:
    _, summary = originals
    result = api().confirm_liquidation(summary, None, as_of=NOW)
    assert result["truth"] == "true"
    assert result["evidence"]["percentile99"] == 100.0
    assert result["evidence"]["reference_hours"] == 168


def test_current_sidechannel_threshold_tamper_is_unknown(
    originals: tuple[Path, dict[str, Any]],
) -> None:
    _, summary = originals
    damaged = {**summary, "risk": {**summary["risk"], "liquidation_percentile99": 1.0}}
    assert api().confirm_liquidation(damaged, None, as_of=NOW)["truth"] == "unknown"


def test_no_record_does_not_mean_no_spike() -> None:
    assert (
        api().confirm_liquidation({"risk": {}, "reference": {}}, None, as_of=NOW)["truth"]
        == "unknown"
    )


def spike_ledger(tmp_path: Path, summary: dict[str, Any], version: int = 1) -> Database:
    common = dict(
        scope_id="positioning:BTCUSDT",
        as_of=NOW,
        data_as_of=NOW,
        source_times={"binance": NOW, "okx": NOW},
        features={},
        state="unknown",
        input_ref="pending",
        input_hash="0" * 64,
        **summary["risk"],
    )
    proof_body = dict(
        symbol="BTCUSDT", as_of=NOW.isoformat(), liquidation_reference=summary["reference"]
    )
    ports = importlib.import_module("packages.kernel.decision_hub_kernel.ports.positioning_risk_v2")
    if version == 2:
        value = ports.PositioningRiskInputV2(**common, liquidation_reference=summary["reference"])
        rules = importlib.import_module(
            "packages.kernel.decision_hub_kernel.application.positioning_risk_v2"
        )
        proof_body["risk_basis"] = rules.risk_basis(value)
        condition = ports.PositioningRiskConditionV2
    else:
        value, condition = PositioningRiskInputV1.model_validate(common), PositioningRiskConditionV1
    raw = json.dumps(proof_body, sort_keys=True).encode()
    proof = tmp_path / "old-input.json"
    proof.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    value = value.model_copy(update=dict(input_ref=str(proof), input_hash=digest))
    db = Database("sqlite+pysqlite:///" + str(tmp_path / "ledger.sqlite3"))
    db.create_all()
    monitor = importlib.import_module(
        "packages.kernel.decision_hub_kernel.application.positioning_risk_monitor"
    )
    plan = monitor.PositioningRiskMonitorService(db).ensure_plan(
        condition(scope_id="positioning:BTCUSDT", rule_id="liquidation.spike")
    )
    with db.session() as session:
        session.add(
            RiskConditionEvaluationRecord(
                evaluation_id="old-real-spike",
                plan_id=plan,
                rule_version=f"positioning.liquidation.spike.v{version}",
                tick_at=NOW,
                evaluated_at=NOW,
                truth_state="true",
                data_state="fresh",
                value_json="200.0",
                reason=None,
                input_json=value.model_dump_json(),
                input_hash=digest,
                episode_id=None,
            )
        )
    return db


@pytest.mark.parametrize("version", [1, 2])
def test_true_evaluation_reuses_frozen_originals(
    originals: tuple[Path, dict[str, Any]],
    tmp_path: Path,
    version: int,
) -> None:
    root, summary = originals
    db = spike_ledger(tmp_path, summary, version)
    reader = api().PositioningLiquidationEvidenceReader(
        db, root / "liquidation", raw_archive=RawBodyArchive(root / "captures/raw")
    )
    try:
        result = reader.recent_liquidation_evidence("BTCUSDT", as_of=NOW + timedelta(hours=23))
        assert result["truth"] == "true"
        assert result["evidence"]["evaluation_id"] == "old-real-spike"
        for delay in (timedelta(hours=24, microseconds=1), timedelta(hours=23, microseconds=1)):
            assert (
                reader.recent_liquidation_evidence("BTCUSDT", as_of=NOW + delay)["truth"]
                == "unknown"
            )
        assert reader.recent_liquidation_evidence("ETHUSDT", as_of=NOW)["truth"] == "unknown"
    finally:
        db.engine.dispose()


@pytest.mark.parametrize("version", [1, 2])
def test_historical_threshold_sidechannel_tamper_is_not_evidence(
    originals: tuple[Path, dict[str, Any]],
    tmp_path: Path,
    version: int,
) -> None:
    root, summary = originals
    db = spike_ledger(tmp_path, summary, version)
    with db.session() as session:
        row = session.query(RiskConditionEvaluationRecord).one()
        value = json.loads(row.input_json)
        value["liquidation_percentile99"] = 1.0
        row.input_json = json.dumps(value)
    reader = api().PositioningLiquidationEvidenceReader(
        db, root / "liquidation", raw_archive=RawBodyArchive(root / "captures/raw")
    )
    try:
        assert reader.recent_liquidation_evidence("BTCUSDT", as_of=NOW)["truth"] == "unknown"
    finally:
        db.engine.dispose()
