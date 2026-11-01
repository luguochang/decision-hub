from __future__ import annotations

import asyncio
import importlib
from types import SimpleNamespace
from typing import Any

import pytest


def api() -> Any:
    try:
        return importlib.import_module("apps.hub_worker.positioning_tick")
    except ModuleNotFoundError:
        pytest.fail("T6 five minute worker installer and finite CLI are missing")


def test_installer_preserves_wrapper_and_five_minute_cadence(monkeypatch: Any) -> None:
    module = api()
    calls: list[str] = []
    clock = [0.0]

    async def original() -> int:
        calls.append("original")
        return 2

    class Runtime:
        async def tick(self) -> int:
            calls.append("positioning")
            return 12

    monkeypatch.setenv("DECISION_HUB_POSITIONING_ENABLED", "1")
    realtime = SimpleNamespace(scheduler=SimpleNamespace(risk_enhancement_tick=original))
    module.install_positioning_on_realtime(
        realtime, object(), runtime=Runtime(), monotonic=lambda: clock[0]
    )
    callback = realtime.scheduler.risk_enhancement_tick
    assert asyncio.run(callback()) == 14
    clock[0] = 299
    assert asyncio.run(callback()) == 2
    clock[0] = 300
    assert asyncio.run(callback()) == 14
    assert calls == ["positioning", "original", "original", "positioning", "original"]


def test_installer_failure_delegates_and_exposes_failed_report(monkeypatch: Any) -> None:
    module = api()
    calls = []

    async def original() -> int:
        calls.append("original")
        return 3

    class Runtime:
        async def tick(self) -> int:
            raise ValueError("explicit_fixture_failure")

    monkeypatch.setenv("DECISION_HUB_POSITIONING_ENABLED", "1")
    realtime = SimpleNamespace(scheduler=SimpleNamespace(risk_enhancement_tick=original))
    module.install_positioning_on_realtime(realtime, object(), runtime=Runtime())
    assert asyncio.run(realtime.scheduler.risk_enhancement_tick()) == 3
    assert calls == ["original"]
    assert realtime.scheduler._positioning_last_report["status"] == "failed"


def test_finite_observation_waits_full_hour_and_keeps_failures(tmp_path: Any) -> None:
    module = api()
    clock = [0.0]
    calls = []

    class Runtime:
        async def tick(self) -> int:
            calls.append(clock[0])
            if len(calls) == 2:
                raise ValueError("explicit_fixture_failure")
            return 12

    async def sleep(seconds: float) -> None:
        clock[0] += seconds

    report = asyncio.run(
        module.observe(
            Runtime(),
            duration=3600,
            interval=300,
            root=tmp_path,
            monotonic=lambda: clock[0],
            sleep=sleep,
        )
    )
    assert report == {"ticks": 13, "elapsed_seconds": 3600}
    assert calls == list(range(0, 3601, 300))
    assert "failed" in (tmp_path / "ticks.jsonl").read_text()


def test_worker_reports_provider_failures_without_claiming_healthy() -> None:
    module = api()
    runtime = SimpleNamespace(
        store=SimpleNamespace(
            record=lambda: dict(
                instruments=[
                    dict(
                        symbol="BTCUSDT",
                        metrics=[dict(status="error")],
                        gaps=["explicit_provider_failure"],
                    )
                ]
            )
        )
    )
    report = module.tick_report(runtime, 12)
    assert report["status"] == "unavailable"
    assert report["evaluations"] == 12
    assert report["source_errors"] == {"BTCUSDT": ["explicit_provider_failure"]}
