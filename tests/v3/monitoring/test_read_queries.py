from datetime import timedelta
from pathlib import Path

from packages.core_v3.monitoring.evaluator import evaluate

from .test_checks import NOW
from .test_evaluator_support import point, setup


def test_active_and_exact_check_queries_preserve_historical_result(tmp_path: Path) -> None:
    store, view = setup(tmp_path)
    monitor_id = view.revision.monitor_id
    assert store.list_active() == (view,)
    assert store.latest_log(monitor_id) is None
    assert store.get_check(monitor_id, 1, NOW) is None
    store.clock = lambda: NOW + timedelta(seconds=5)
    first_point = point(store, 0, "81000")
    first = store.record_check(
        monitor_id,
        revision=1,
        generation=1,
        tick_at=NOW,
        evaluation=evaluate(view, tick_at=NOW, checked_at=store.clock(), current=first_point),
    )
    current = store.get(monitor_id)
    assert current is not None
    store.clock = lambda: NOW + timedelta(minutes=1, seconds=5)
    second = store.record_check(
        monitor_id,
        revision=1,
        generation=current.generation,
        tick_at=NOW + timedelta(minutes=1),
        evaluation=evaluate(
            current,
            tick_at=NOW + timedelta(minutes=1),
            checked_at=store.clock(),
            current=point(store, 1, "79000"),
            previous=first.log,
            previous_observation=first_point,
        ),
    )
    assert second.trigger is not None
    assert store.list_active() == ()
    assert store.latest_log(monitor_id) == second.log
    assert store.get_check(monitor_id, 1, NOW) == first
    assert store.get_check(monitor_id, 1, NOW + timedelta(minutes=1)) == second
