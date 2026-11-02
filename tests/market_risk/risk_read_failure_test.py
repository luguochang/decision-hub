from __future__ import annotations

import asyncio
import importlib
import sqlite3
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import risk_evidence_test
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from packages.kernel.decision_hub_kernel.persistence.db import Database
from packages.provider_adapters.research.raw_capture import RawBodyArchive

AT = datetime(2026, 11, 2, 12, tzinfo=UTC)
originals = risk_evidence_test.originals


def api() -> Any:
    return importlib.import_module(
        "packages.kernel.decision_hub_kernel.application.positioning_liquidation_evidence"
    )


@pytest.mark.parametrize("failure_at", ["session", "query"])
def test_public_reader_returns_cause_bound_unknown_on_sqlalchemy_read_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure_at: str,
) -> None:
    database = Database("sqlite+pysqlite:///" + str(tmp_path / "no-tables.sqlite3"))
    original_session, calls = database.session, []

    def observed_session() -> AbstractContextManager[Session]:
        calls.append("session")
        if failure_at == "session":
            cause = sqlite3.OperationalError("bounded session fixture unavailable")
            raise OperationalError("SELECT bounded liquidation evidence", {}, cause)
        return original_session()

    monkeypatch.setattr(database, "session", observed_session)
    reader = api().PositioningLiquidationEvidenceReader(
        database, tmp_path / "liquidation", raw_archive=RawBodyArchive(tmp_path / "raw")
    )
    try:
        result = reader.recent_liquidation_evidence("BTCUSDT", as_of=AT)
        assert result["truth"] == "unknown"
        assert result["evidence"] is None
        assert "OperationalError" in result["reasons"][0]
        assert (
            "bounded session fixture unavailable" if failure_at == "session" else "no such table"
        ) in result["reasons"][0]
        assert calls == ["session"]
    finally:
        database.engine.dispose()


def test_failed_prior_read_preserves_gap_without_erasing_current_ready_positive(
    originals: tuple[Path, dict[str, Any]],
    tmp_path: Path,
) -> None:
    _, summary = originals
    database = Database("sqlite+pysqlite:///" + str(tmp_path / "no-tables.sqlite3"))
    reader = api().PositioningLiquidationEvidenceReader(
        database, tmp_path / "liquidation", raw_archive=RawBodyArchive(tmp_path / "raw")
    )
    try:
        prior = reader.recent_liquidation_evidence("BTCUSDT", as_of=AT)
        result = api().confirm_liquidation(summary, prior, as_of=AT)
        assert result["truth"] == "true"
        assert result["evidence"]["kind"] == "current"
        assert result["evidence"]["reference_hours"] == 168
        assert result["reasons"] == prior["reasons"]
        absent = api().confirm_liquidation({"risk": {}, "reference": {}}, prior, as_of=AT)
        assert absent["truth"] == "unknown"
        assert all(reason in absent["reasons"] for reason in prior["reasons"])
    finally:
        database.engine.dispose()


@pytest.mark.parametrize("symbol,at", [("DOGEUSDT", AT), ("BTCUSDT", datetime(2026, 11, 2))])
def test_scope_and_timezone_misuse_are_not_swallowed(
    tmp_path: Path,
    symbol: str,
    at: datetime,
) -> None:
    database = Database("sqlite+pysqlite:///" + str(tmp_path / "unused.sqlite3"))
    reader = api().PositioningLiquidationEvidenceReader(
        database, tmp_path / "liquidation", raw_archive=RawBodyArchive(tmp_path / "raw")
    )
    try:
        with pytest.raises(ValueError, match="scope_or_timezone_invalid"):
            reader.recent_liquidation_evidence(symbol, as_of=at)
    finally:
        database.engine.dispose()


def test_real_full_sampler_keeps_full_funding_record_when_prior_read_fails(tmp_path: Path) -> None:
    from packages.kernel.decision_hub_kernel.application.positioning_live_full import (
        PositioningFullLiveSampler,
    )

    database = Database("sqlite+pysqlite:///" + str(tmp_path / "no-tables.sqlite3"))
    reader = api().PositioningLiquidationEvidenceReader(
        database, tmp_path / "liquidation", raw_archive=RawBodyArchive(tmp_path / "captures/raw")
    )
    sampler = PositioningFullLiveSampler(
        root=tmp_path,
        history_root=tmp_path / "no-history",
        model_index=tmp_path / "no-model",
        clock=lambda: AT,
        evidence_reader=reader,
        transport=httpx.MockTransport(lambda request: httpx.Response(503, json={"fixture": True})),
    )
    try:
        value = asyncio.run(sampler("BTCUSDT"))
        full = value["live_observation"]
        assert value["symbol"] == "BTCUSDT"
        assert datetime.fromisoformat(full["funding"]["as_of"]) == AT
        assert full["funding"]["semantics"] == "current_indicative_vs_realized_history"
        assert full["state_conditions"]["C"] == "unknown"
        assert any(
            "no such table" in reason for reason in full["liquidation_confirmation"]["reasons"]
        )
        assert Path(full["input_ref"]).is_file()
    finally:
        database.engine.dispose()
