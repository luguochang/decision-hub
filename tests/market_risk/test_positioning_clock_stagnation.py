from __future__ import annotations

import asyncio
import importlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from packages.kernel.decision_hub_kernel.ports.positioning import PositioningSnapshotV1

clock_module = importlib.import_module(
    "packages.kernel.decision_hub_kernel.application.positioning_clock"
)
runtime_module = importlib.import_module(
    "packages.kernel.decision_hub_kernel.application.positioning_runtime"
)
tick_module = importlib.import_module("apps.hub_worker.positioning_tick")

NOW = datetime(2026, 11, 1, 18, 17, 6, tzinfo=UTC)


def row(lead: float = 4.429932) -> PositioningSnapshotV1:
    return PositioningSnapshotV1.model_validate(
        dict(
            symbol="BTCUSDT",
            venue="okx",
            metric="oi_value",
            status="ok",
            value="1",
            unit="USD",
            fetched_at=NOW,
            period_end=NOW + timedelta(seconds=lead),
            source_url="https://example.test/explicit-stagnation-fixture",
            raw_sha256="a" * 64,
        )
    )


def transient():
    clock = [NOW]
    waits = []
    mono = [0.0]

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        mono[0] += seconds
        if len(waits) == 1:
            clock[0] += timedelta(seconds=4.427833)
        elif len(waits) >= 3:
            clock[0] += timedelta(seconds=seconds)

    return clock, waits, mono, sleep


def test_source_transient_zero_utc_then_real_progress_uses_bounded_backoff() -> None:
    clock, waits, mono, sleep = transient()
    result = asyncio.run(
        clock_module.observe_source_clock(
            [row()], clock=lambda: clock[0], sleep=sleep, monotonic=lambda: mono[0]
        )
    )
    assert result["status"] == "caught_up"
    assert len(waits) == 3 and waits[2] > waits[1] > 0
    assert sum(waits) <= 30
    assert result["as_of"] == clock[0].isoformat()
    period = row().period_end
    assert period is not None and clock[0] >= period


def test_runtime_due_same_counterexample_does_not_skip_collection() -> None:
    clock, waits, _, sleep = transient()
    unused: Any = object()
    runtime = runtime_module.PositioningMonitorRuntime(
        unused, unused, unused, clock=lambda: clock[0], sleep=sleep
    )
    asyncio.run(runtime._wait_due(NOW + timedelta(seconds=4.429932)))
    assert len(waits) == 3 and clock[0] >= NOW + timedelta(seconds=4.429932)


def test_true_short_frozen_clock_stops_finitely_with_safe_diagnostics() -> None:
    waits = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    unused: Any = object()
    target = NOW + timedelta(seconds=0.002099)
    runtime = runtime_module.PositioningMonitorRuntime(
        unused, unused, unused, clock=lambda: NOW, sleep=sleep
    )
    with pytest.raises(ValueError, match="positioning_runtime_clock_not_due") as caught:
        asyncio.run(runtime._wait_due(target))
    assert 1 < len(waits) <= 4 and all(0 < value <= 0.05 for value in waits)
    details = getattr(caught.value, "clock_wait_details", None)
    assert details is not None
    assert details["target"] == target.isoformat() and details["after"] == NOW.isoformat()
    assert details["gaps"] and details["wait_requests_seconds"] == waits
    assert details["before"] == NOW.isoformat()


def test_long_frozen_await_still_fails_closed_without_retry() -> None:
    waits = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    after, gaps, _ = asyncio.run(
        clock_module.wait_until_clock(NOW + timedelta(seconds=1), clock=lambda: NOW, sleep=sleep)
    )
    assert after == NOW and gaps and waits == [1]


def test_source_budget_not_extended_by_short_stagnation() -> None:
    waits = []
    mono = [0.0]

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        mono[0] += seconds

    after, gaps, _ = asyncio.run(
        clock_module.wait_until_clock(
            NOW + timedelta(seconds=0.002),
            clock=lambda: NOW,
            sleep=sleep,
            max_wait_seconds=0.004,
            monotonic=lambda: mono[0],
        )
    )
    assert sum(waits) <= 0.004 and after == NOW and gaps


def test_utc_regression_is_immediate_rejection() -> None:
    clock = [NOW]
    waits = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        clock[0] -= timedelta(seconds=1)

    after, gaps, _ = asyncio.run(
        clock_module.wait_until_clock(
            NOW + timedelta(seconds=0.002), clock=lambda: clock[0], sleep=sleep
        )
    )
    assert len(waits) == 1 and "positioning_clock_regressed" in gaps and after < NOW


def test_cancellation_during_stagnation_backoff_is_joined() -> None:
    async def run() -> None:
        clock = [NOW]
        waits = []

        async def sleep(seconds: float) -> None:
            waits.append(seconds)
            if len(waits) == 1:
                clock[0] += timedelta(seconds=4.427833)
            elif len(waits) >= 3:
                raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await clock_module.observe_source_clock([row()], clock=lambda: clock[0], sleep=sleep)
        assert len(waits) == 3
        assert all(task is asyncio.current_task() or task.done() for task in asyncio.all_tasks())

    asyncio.run(run())


def test_cycle_failed_report_retains_only_safe_clock_details() -> None:
    async def run() -> None:
        unused: Any = object()

        async def frozen(seconds: float) -> None:
            pass

        runtime = runtime_module.PositioningMonitorRuntime(
            unused, unused, unused, clock=lambda: NOW, sleep=frozen
        )

        async def fail() -> int:
            await runtime._wait_due(NOW + timedelta(seconds=0.002))
            return 12

        runtime.scheduled_tick = fail
        scheduler = SimpleNamespace()
        assert await tick_module._cycle(scheduler, runtime, scheduled=True) == 0
        report = scheduler._positioning_last_report
        assert report["status"] == "failed"
        assert (
            report["clock_wait_details"]["target"] == (NOW + timedelta(seconds=0.002)).isoformat()
        )
        assert set(report["clock_wait_details"]) == {
            "target",
            "before",
            "after",
            "gaps",
            "wait_requests_seconds",
            "wait_limit_seconds",
        }

    asyncio.run(run())
