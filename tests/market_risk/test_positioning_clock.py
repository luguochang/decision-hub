from __future__ import annotations

import asyncio
import copy
import importlib
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from packages.kernel.decision_hub_kernel.application.positioning_live import source_times
from packages.kernel.decision_hub_kernel.ports.positioning import PositioningSnapshotV1

NOW = datetime(2026, 11, 2, 12, tzinfo=UTC)


def api() -> Any:
    try:
        return importlib.import_module(
            "packages.kernel.decision_hub_kernel.application.positioning_clock"
        )
    except ModuleNotFoundError:
        pytest.fail("T6 bounded observation of legitimate source-clock lead is missing")


def primary(lead: float = 4) -> list[PositioningSnapshotV1]:
    return [
        PositioningSnapshotV1.model_validate(
            dict(
                symbol="BTCUSDT",
                venue="binance",
                metric=name,
                status="ok",
                value="1",
                unit="USDT" if name == "oi_value" else "rate",
                fetched_at=NOW,
                period_end=NOW + timedelta(seconds=lead) if name == "oi_value" else NOW,
                source_url="https://example.test/explicit-clock-fixture",
                raw_sha256="a" * 64,
            )
        )
        for name in ("oi_value", "global_ls_ratio", "taker_ratio", "funding_rate")
    ]


@pytest.mark.parametrize("lead", [4, 30])
def test_real_clock_catchup_only_then_permits_fresh_sources(lead: float) -> None:
    module = api()
    clock, waits = [NOW], []
    rows = primary(lead)
    before = copy.deepcopy(rows)
    assert source_times(rows, as_of=NOW)["binance"] is None

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        clock[0] += timedelta(seconds=seconds)

    result = asyncio.run(module.observe_source_clock(rows, clock=lambda: clock[0], sleep=sleep))
    assert waits == [lead]
    assert result["status"] == "caught_up"
    assert result["as_of"] == clock[0].isoformat()
    assert clock[0] == NOW + timedelta(seconds=lead)
    assert source_times(rows, as_of=clock[0])["binance"] == NOW.isoformat()
    assert rows == before


@pytest.mark.parametrize("invalid", ["future_receipt", "excessive_period"])
def test_invalid_future_evidence_is_not_awaited_or_called_fresh(invalid: str) -> None:
    module = api()
    rows = primary(0)
    rows[0] = (
        rows[0].model_copy(update={"fetched_at": NOW + timedelta(seconds=1)})
        if (invalid == "future_receipt")
        else rows[0].model_copy(update={"period_end": NOW + timedelta(seconds=31)})
    )
    waits = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    result = asyncio.run(module.observe_source_clock(rows, clock=lambda: NOW, sleep=sleep))
    assert waits == []
    assert result["as_of"] == NOW.isoformat()
    assert result["status"] == "unknown"
    assert result["gaps"]
    assert source_times(rows, as_of=NOW)["binance"] is None


@pytest.mark.parametrize("behavior", ["stalled", "exception", "regression"])
def test_sleep_cannot_invent_time_or_hide_failure(behavior: str) -> None:
    module = api()
    clock = [NOW]

    async def sleep(seconds: float) -> None:
        if behavior == "exception":
            raise OSError("explicit_test_sleep_failure")
        if behavior == "regression":
            clock[0] -= timedelta(seconds=1)

    result = asyncio.run(
        module.observe_source_clock(primary(), clock=lambda: clock[0], sleep=sleep)
    )
    assert result["as_of"] == clock[0].isoformat()
    assert result["status"] == "unknown"
    assert result["gaps"]
    assert source_times(primary(), as_of=clock[0])["binance"] is None


def test_no_lead_needs_no_sleep_and_cancellation_propagates() -> None:
    module = api()
    waits = []

    async def cancelled(seconds: float) -> None:
        waits.append(seconds)
        raise asyncio.CancelledError

    result = asyncio.run(
        module.observe_source_clock(primary(0), clock=lambda: NOW, sleep=cancelled)
    )
    assert result["status"] == "not_needed" and waits == []
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(module.observe_source_clock(primary(), clock=lambda: NOW, sleep=cancelled))


def test_actual_wait_has_thirty_second_timeout(monkeypatch: Any) -> None:
    module = api()
    timeouts = []

    async def sleep(seconds: float) -> None:
        raise AssertionError("timeout stub must close this coroutine")

    async def timeout(awaitable: Any, timeout: float) -> None:
        timeouts.append(timeout)
        awaitable.close()
        raise TimeoutError("explicit_test_timeout")

    monkeypatch.setattr(module.asyncio, "wait_for", timeout)
    result = asyncio.run(module.observe_source_clock(primary(), clock=lambda: NOW, sleep=sleep))
    assert timeouts == [30]
    assert result["status"] == "unknown" and result["as_of"] == NOW.isoformat()
    assert result["gaps"]


def test_real_early_wake_rechecks_remaining_time_without_future_cutoff() -> None:
    module = api()
    clock = [NOW]
    waits = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        advance = seconds - 0.002099 if len(waits) == 1 else seconds
        clock[0] += timedelta(seconds=advance)

    result = asyncio.run(
        module.observe_source_clock(primary(4.429932), clock=lambda: clock[0], sleep=sleep)
    )
    assert len(waits) == 2
    assert waits[1] == pytest.approx(0.002099)
    assert result["status"] == "caught_up"
    assert result["as_of"] == clock[0].isoformat()
    assert clock[0] == NOW + timedelta(seconds=4.429932)
    assert source_times(primary(4.429932), as_of=clock[0])["binance"] == NOW.isoformat()


def test_all_clock_rechecks_share_one_thirty_second_budget() -> None:
    module = api()
    clock = [NOW]
    elapsed = [0.0]
    waits = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        elapsed[0] += seconds
        clock[0] += timedelta(seconds=max(0, seconds - 0.001))

    result = asyncio.run(
        module.observe_source_clock(
            primary(30), clock=lambda: clock[0], sleep=sleep, monotonic=lambda: elapsed[0]
        )
    )
    assert sum(waits) <= 30 and elapsed[0] <= 30
    assert result["status"] == "unknown" and result["as_of"] == clock[0].isoformat()
    assert any("budget" in gap for gap in result["gaps"])
