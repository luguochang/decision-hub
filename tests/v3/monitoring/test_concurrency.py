from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Barrier

from packages.core_v3.monitoring.records import CheckCommit
from packages.core_v3.monitoring.storage import MonitorStore

from .test_checks import NOW, assessment, environment


def test_concurrent_duplicate_tick_commits_once_with_stable_followup_id(tmp_path: Path) -> None:
    first, monitor_id, refs = environment(tmp_path)
    other = MonitorStore(first.db_path, artifacts=first.artifacts, clock=first.clock)
    barrier = Barrier(2)

    def call(store: MonitorStore) -> CheckCommit:
        barrier.wait(timeout=10)
        return store.record_check(
            monitor_id,
            revision=1,
            generation=1,
            tick_at=NOW + timedelta(minutes=1),
            evaluation=assessment(refs),
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(call, store) for store in (first, other)]
        results = [item.result(timeout=30) for item in futures]
    assert results[0] == results[1]
    assert results[0].trigger is not None
    assert len(first.read_logs(monitor_id)) == 1 and len(first.pending_actions()) == 2
