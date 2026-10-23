from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.monitoring.evaluator_models import MinuteObservation
from packages.core_v3.monitoring.models import MonitorSpec, Symbol
from packages.core_v3.monitoring.worker import MonitorWorker

from .test_checks import NOW
from .test_evaluator_support import setup
from .test_models import manual_spec
from .test_monitor_worker_support import Clock, Source


async def test_ordinary_stop_drains_inflight_tick_without_cancelling_it(tmp_path: Path) -> None:
    store, view = setup(tmp_path)
    clock = Clock()
    store.clock = clock.read

    class StopSource(Source):
        async def collect(
            self, symbol: Symbol, tick_at: datetime, *, timeout_seconds: float = 5
        ) -> MinuteObservation:
            worker.stop()
            return await super().collect(symbol, tick_at, timeout_seconds=timeout_seconds)

    source = StopSource(store, {0: "81000"})
    worker = MonitorWorker(store, source, clock=clock.read)
    await worker.run_forever()
    assert len(source.calls) == 1
    assert store.read_logs(view.revision.monitor_id)[0].evaluation.result == "no_match"


async def test_monotonic_wake_after_gap_evaluates_current_minute_only(tmp_path: Path) -> None:
    store, view = setup(tmp_path)
    clock = Clock()
    store.clock = clock.read
    source = Source(store, {0: "81000", 3: "79000"})
    worker = MonitorWorker(store, source, clock=clock.read, monotonic=clock.monotonic)
    sleeps = 0

    async def wake(_seconds: float) -> None:
        nonlocal sleeps
        sleeps += 1
        if sleeps == 1:
            clock.elapsed += 190
            clock.now = NOW + timedelta(minutes=3, seconds=15)
        else:
            worker.stop()

    worker.sleep = wake
    await worker.run_forever()
    logs = store.read_logs(view.revision.monitor_id)
    assert [row.tick_at for row in logs] == [NOW, NOW + timedelta(minutes=3)]
    assert logs[-1].evaluation.result == "unknown"
    assert logs[-1].evaluation.reason == "gap_baseline_set"


async def test_btc_failure_preserves_eth_evaluation_with_same_tick(tmp_path: Path) -> None:
    store, btc = setup(tmp_path, kind="price_threshold")
    eth_id = str(uuid4())
    store.create(
        eth_id,
        MonitorSpec.model_validate(
            {
                **manual_spec(),
                "symbol": "ETH-USDT-PERP",
                "condition": {"kind": "price_threshold", "operator": "gt", "threshold": "1000"},
            }
        ),
        command_id=str(uuid4()),
    )
    clock = Clock()
    store.clock = clock.read

    class AssetSource(Source):
        async def collect(
            self, symbol: Symbol, tick_at: datetime, *, timeout_seconds: float = 5
        ) -> MinuteObservation:
            if symbol == "BTC-USDT-PERP":
                self.calls.append((symbol, tick_at))
                raise CoreError(ErrorCode.FEATURE_NOT_FOUND, "合成单次超时")
            return await super().collect(symbol, tick_at, timeout_seconds=timeout_seconds)

    source = AssetSource(store, {0: "2000"})
    result = await MonitorWorker(store, source, clock=clock.read).tick_once(NOW)
    assert result.committed == 2 and len(source.calls) == 2
    assert store.read_logs(btc.revision.monitor_id)[0].evaluation.result == "unknown"
    assert store.read_logs(eth_id)[0].evaluation.result == "match"
