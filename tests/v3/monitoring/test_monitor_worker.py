from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from packages.core_v3.monitoring.models import MonitorSpec
from packages.core_v3.monitoring.worker import MonitorWorker
from packages.core_v3.research.request_queue import RequestStore

from .test_checks import NOW
from .test_evaluator_support import setup
from .test_models import manual_spec
from .test_monitor_worker_support import Clock, Source


async def test_restart_reuses_committed_baseline_then_enqueues_one_followup(tmp_path: Path) -> None:
    store, view = setup(tmp_path)
    clock = Clock()
    store.clock = clock.read
    source = Source(store, {0: "81000", 1: "79000"})
    requests = RequestStore(store.db_path, clock=clock.read)
    first = MonitorWorker(store, source, requests=requests, clock=clock.read)
    await first.tick_once(NOW)
    restarted = MonitorWorker(store, source, requests=requests, clock=clock.read)
    await restarted.tick_once(NOW)
    assert len(source.calls) == 1
    clock.now = NOW + timedelta(minutes=1, seconds=5)
    await restarted.tick_once(NOW + timedelta(minutes=1))
    logs = store.read_logs(view.revision.monitor_id)
    assert [item.evaluation.result for item in logs] == ["no_match", "match"]
    assert len(logs[-1].evaluation.observations) == 2
    commit = store.get_check(view.revision.monitor_id, 1, NOW + timedelta(minutes=1))
    assert commit is not None and commit.trigger is not None
    assert commit.trigger.followup_request_id is not None
    assert requests.get(commit.trigger.followup_request_id) is not None
    assert store.pending_actions() == ()
    assert len(source.calls) == 2


async def test_missing_tick_resets_crossing_and_never_backfills_hit(tmp_path: Path) -> None:
    store, view = setup(tmp_path)
    clock, source = Clock(), Source(store, {0: "81000", 1: None, 2: "79000", 3: "78000"})
    store.clock = clock.read
    worker = MonitorWorker(store, source, clock=clock.read)
    for minute in range(4):
        clock.now = NOW + timedelta(minutes=minute, seconds=5)
        await worker.tick_once(NOW + timedelta(minutes=minute))
    assert [x.evaluation.result for x in store.read_logs(view.revision.monitor_id)] == [
        "no_match",
        "unknown",
        "no_match",
        "no_match",
    ]
    current = store.get(view.revision.monitor_id)
    assert current is not None and current.status == "active"


async def test_asset_failure_does_not_hide_time_check(tmp_path: Path) -> None:
    store, price = setup(tmp_path)
    clock, source = Clock(), Source(store, {0: None})
    raw = {
        **manual_spec(),
        "origin": "manual_time",
        "create_followup": False,
        "condition": {"kind": "time_reached", "at": NOW},
    }
    time_id = str(uuid4())
    store.create(time_id, MonitorSpec.model_validate(raw), command_id=str(uuid4()))
    store.clock = clock.read
    await MonitorWorker(store, source, clock=clock.read).tick_once(NOW)
    assert store.read_logs(price.revision.monitor_id)[0].evaluation.result == "unknown"
    assert store.read_logs(time_id)[0].evaluation.result == "match"
