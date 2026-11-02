from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.hub_worker.positioning_tick import build_runtime
from packages.kernel.decision_hub_kernel.persistence.db import Database


def test_default_worker_entry_samples_full_unknown_without_borrowing_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DECISION_HUB_POSITIONING_HISTORY_ROOT", str(tmp_path / "missing-history"))
    monkeypatch.setenv("DECISION_HUB_POSITIONING_FUNDING_ROOT", str(tmp_path / "funding"))
    database = Database("sqlite+pysqlite:///" + (tmp_path / "private.sqlite3").as_posix())
    database.create_all()
    runtime = build_runtime(database, tmp_path)
    sampler: Any = runtime.sampler
    transport = httpx.MockTransport(lambda request: httpx.Response(503, json={"unavailable": True}))
    original_init = httpx.AsyncClient.__init__

    def guarded_init(self: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
        assert kwargs.get("transport") is transport and kwargs.get("proxy") is None
        original_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", guarded_init)
    sampler.adapter.transport = transport
    sampler.adapter.proxy = None
    sampler.tail.transport = transport
    sampler.tail.proxy = None
    if hasattr(sampler, "funding_history"):
        sampler.funding_history.transport = transport
        sampler.funding_history.proxy = None
    result = asyncio.run(runtime._sample("BTCUSDT"))  # pyright: ignore[reportPrivateUsage]
    assert "live_observation" in result
    assert result["feature_semantics"] == "binance-research-proxy.v1"
    assert result["live_observation"]["state"] == "unknown"
    assert result["live_observation"]["values"]["f3"] is None
    assert result["live_observation"]["crowding"] == {"long": None, "short": None}
    assert any("okx" in reason for reason in result["live_observation"]["missing"])
    database.engine.dispose()
