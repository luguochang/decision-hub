from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from packages.kernel.decision_hub_kernel.persistence.db import Database
from packages.kernel.decision_hub_kernel.persistence.risk_records import (
    RiskAlertRecord,
    RiskConditionEvaluationRecord,
)

NOW = datetime(2026, 11, 2, tzinfo=UTC)


def test_sampler_actual_entry_preserves_proxy_and_binds_full_missing(tmp_path: Path) -> None:
    try:
        module = importlib.import_module(
            "packages.kernel.decision_hub_kernel.application.positioning_live_full")
    except ModuleNotFoundError:
        pytest.fail("full live sampler entry is missing")
    sampler = module.PositioningFullLiveSampler(
        root=tmp_path, history_root=tmp_path / "no-history",
        model_index=tmp_path / "no-model.json", clock=lambda: NOW,
        transport=httpx.MockTransport(lambda request: httpx.Response(503, json={"failed": True})),
    )
    result = asyncio.run(sampler("BTCUSDT"))
    assert result["features"]["f3"] is None
    full = result["live_observation"]
    assert full["values"]["f3"] is None
    assert full["state_conditions"]["C"] == "unknown"
    assert any("okx" in reason for reason in full["missing"])
    raw = Path(full["input_ref"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == full["input_sha256"]
    proof = json.loads(raw)
    assert proof["risk_basis"]["liquidation_complete"] is False
    assert proof["risk_basis"]["liquidation_percentile99"] is None
    assert proof["live_observation"]["funding"]["semantics"] == (
        "current_indicative_vs_realized_history")
    assert result["feature_semantics"] == "binance-research-proxy.v1"


def test_real_sampler_runtime_and_ledger_emit_stale_fact_with_bound_full_input(
    tmp_path: Path,
) -> None:
    from packages.kernel.decision_hub_kernel.application.positioning_live_full import (
        PositioningFullLiveSampler,
    )
    from packages.kernel.decision_hub_kernel.application.positioning_runtime import (
        PositioningMonitorRuntime,
        PositioningRuntimeStore,
    )

    database = Database("sqlite+pysqlite:///" + (tmp_path / "risk.sqlite3").as_posix())
    database.create_all()
    sampler = PositioningFullLiveSampler(
        root=tmp_path, history_root=tmp_path / "missing-history",
        model_index=tmp_path / "missing-model.json", clock=lambda: NOW,
        transport=httpx.MockTransport(lambda request: httpx.Response(503, json={"failed": True})),
    )
    runtime = PositioningMonitorRuntime(
        database, PositioningRuntimeStore(tmp_path), sampler, clock=lambda: NOW,
        full_semantics=True,
    )
    assert asyncio.run(runtime.tick()) == 12
    with database.session() as session:
        evaluations = session.query(RiskConditionEvaluationRecord).all()
        alerts = session.query(RiskAlertRecord).all()
        assert len(evaluations) == 12
        assert len(alerts) == 2
        assert all(row.rule_version.endswith(".v2") for row in evaluations)
        assert all(row.alarm_kind == "positioning_observation" for row in alerts)
        for row in alerts:
            payload = json.loads(row.payload_json)
            assert payload["protection"]["message"] is None
            assert not payload["financial_qualified"] and not payload["execution_authorized"]
    overview = runtime.store.overview("owner", as_of=NOW)
    assert overview["schema_version"] == "positioning-overview.v2"
    assert all(row["live_observation"]["values"]["f3"] is None
               for row in overview["instruments"])
    database.engine.dispose()
