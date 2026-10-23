from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from packages.core_v3.monitoring.evaluator_models import MinuteObservation
from packages.core_v3.monitoring.models import Symbol
from packages.core_v3.monitoring.worker import MonitorWorker

from .test_checks import NOW
from .test_evaluator_support import setup
from .test_monitor_worker_support import Clock, Source


async def test_disable_during_network_cannot_commit_stale_hit(tmp_path: Path) -> None:
    store, view = setup(tmp_path, kind="price_threshold")
    clock = Clock()
    store.clock = clock.read

    class DisableSource(Source):
        async def collect(
            self, symbol: Symbol, tick_at: datetime, *, timeout_seconds: float = 5
        ) -> MinuteObservation:
            store.disable(
                view.revision.monitor_id,
                expected_revision=1,
                expected_generation=1,
                command_id=str(uuid4()),
            )
            return await super().collect(symbol, tick_at, timeout_seconds=timeout_seconds)

    result = await MonitorWorker(
        store, DisableSource(store, {0: "79000"}), clock=clock.read
    ).tick_once(NOW)
    assert result.errors == 1 and result.committed == 0
    assert store.read_logs(view.revision.monitor_id) == ()


async def test_late_response_cannot_backdate_a_price_hit(tmp_path: Path) -> None:
    store, view = setup(tmp_path, kind="price_threshold")
    clock = Clock()
    store.clock = clock.read

    class LateSource(Source):
        async def collect(
            self, symbol: Symbol, tick_at: datetime, *, timeout_seconds: float = 5
        ) -> MinuteObservation:
            result = await super().collect(symbol, tick_at, timeout_seconds=timeout_seconds)
            clock.now += timedelta(seconds=61)
            return result

    await MonitorWorker(store, LateSource(store, {0: "79000"}), clock=clock.read).tick_once(NOW)
    log = store.read_logs(view.revision.monitor_id)[0]
    assert log.evaluation.result == "unknown" and log.evaluation.reason == "tick_not_current"
    assert log.evaluation.checked_at == clock.now


async def test_gap_is_unknown_then_current_bar_becomes_next_real_baseline(tmp_path: Path) -> None:
    store, view = setup(tmp_path)
    clock, source = Clock(), Source(store, {0: "81000", 2: "82000", 3: "79000"})
    store.clock = clock.read
    worker = MonitorWorker(store, source, clock=clock.read)
    for minute in (0, 2, 3):
        clock.now = NOW + timedelta(minutes=minute, seconds=5)
        await worker.tick_once(NOW + timedelta(minutes=minute))
    logs = store.read_logs(view.revision.monitor_id)
    assert [x.evaluation.result for x in logs] == ["no_match", "unknown", "match"]
    assert logs[1].evaluation.reason == "gap_baseline_set"
    assert logs[-1].evaluation.observations[0].event_at == NOW + timedelta(minutes=2)


async def test_process_start_in_current_minute_compensates_without_backfill(tmp_path: Path) -> None:
    store, view = setup(tmp_path)
    clock, source = Clock(NOW + timedelta(seconds=10)), Source(store, {0: "79000"})
    store.clock = clock.read
    worker = MonitorWorker(store, source, clock=clock.read, monotonic=clock.monotonic)

    async def stop_sleep(_seconds: float) -> None:
        worker.stop()

    worker.sleep = stop_sleep
    await worker.run_forever()
    logs = store.read_logs(view.revision.monitor_id)
    assert len(logs) == 1 and logs[0].tick_at == NOW
    assert logs[0].evaluation.result == "no_match"
