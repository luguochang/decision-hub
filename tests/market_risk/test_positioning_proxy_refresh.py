from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from typing import Any

import httpx
import pytest

from packages.kernel.decision_hub_kernel.application import positioning_live as live
from packages.kernel.decision_hub_kernel.application.positioning_live_full import (
    PositioningFullLiveSampler,
)
from packages.provider_adapters.research.raw_capture import CapturingAsyncClient

NOW = datetime(2026, 11, 5, tzinfo=UTC)


def unavailable(request: httpx.Request) -> httpx.Response:
    return httpx.Response(503, json={"fixture_unavailable": request.url.path})


def sampler(root: Path, full: bool, **kwargs: Any) -> Any:
    factory = PositioningFullLiveSampler if full else live.PositioningLiveSampler
    return factory(
        root=root,
        history_root=root / "missing-history",
        model_index=root / "missing-model.json",
        clock=lambda: NOW,
        **kwargs,
    )


def capture_clients(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str | None]]:
    seen: list[tuple[str, str | None]] = []

    def factory(name: str) -> Any:
        def client(*args: Any, **kwargs: Any) -> CapturingAsyncClient:
            seen.append((name, kwargs.pop("proxy", None)))
            assert kwargs.get("trust_env") is False
            kwargs["transport"] = httpx.MockTransport(unavailable)
            return CapturingAsyncClient(*args, **kwargs)

        return client

    for name in ["positioning", "positioning_history", "positioning_funding_history"]:
        module = import_module("packages.provider_adapters.market." + name)
        monkeypatch.setattr(module, "CapturingAsyncClient", factory(name))
    return seen


@pytest.mark.parametrize("full", [False, True])
@pytest.mark.parametrize("next_proxy", ["http://127.0.0.1:7892", None])
def test_next_collection_uses_changed_or_removed_system_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, full: bool, next_proxy: str | None
) -> None:
    endpoint: list[str | None] = ["http://127.0.0.1:7890"]
    monkeypatch.setattr(live, "getproxies", lambda: {"https": endpoint[0]} if endpoint[0] else {})
    full_module = import_module(
        "packages.kernel.decision_hub_kernel.application.positioning_live_full"
    )
    monkeypatch.setattr(
        full_module, "getproxies", lambda: {"https": endpoint[0]} if endpoint[0] else {}
    )
    seen = capture_clients(monkeypatch)
    current = sampler(tmp_path, full)
    asyncio.run(current("BTCUSDT"))
    assert seen and all(proxy == endpoint[0] for _, proxy in seen)
    seen.clear()
    endpoint[0] = next_proxy
    result = asyncio.run(current("ETHUSDT"))
    assert len(result["metrics"]) == 14
    assert seen and all(proxy == next_proxy for _, proxy in seen)
    expected = {"positioning", "positioning_history"}
    if full:
        expected.add("positioning_funding_history")
    assert {name for name, _ in seen} == expected


@pytest.mark.parametrize("full", [False, True])
def test_mock_transport_does_not_read_system_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, full: bool
) -> None:
    def reject_proxy_read() -> dict[str, str]:
        raise AssertionError("injected transport must not read the system proxy")

    monkeypatch.setattr(live, "getproxies", reject_proxy_read)
    full_module = import_module(
        "packages.kernel.decision_hub_kernel.application.positioning_live_full"
    )
    monkeypatch.setattr(full_module, "getproxies", reject_proxy_read)
    current = sampler(tmp_path, full, transport=httpx.MockTransport(unavailable))
    result = asyncio.run(current("BTCUSDT"))
    assert len(result["metrics"]) == 14
    assert all(metric["status"] == "error" for metric in result["metrics"])
