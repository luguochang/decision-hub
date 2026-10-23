from datetime import timedelta
from pathlib import Path

from packages.core_v3.monitoring.evaluator import evaluate

from .test_checks import NOW
from .test_evaluator_support import point, setup


def test_level_can_match_first_observation_but_crossing_only_sets_baseline(tmp_path: Path) -> None:
    store, crossing = setup(tmp_path)
    low = point(store, 1, "79000.000000000000000001")
    result = evaluate(
        crossing,
        tick_at=NOW + timedelta(minutes=1),
        checked_at=NOW + timedelta(minutes=1, seconds=5),
        current=low,
    )
    assert result.result == "no_match" and result.reason == "baseline_set"
    _, level = setup(tmp_path / "level", kind="price_threshold")
    assert (
        evaluate(
            level, tick_at=NOW + timedelta(minutes=1), checked_at=result.checked_at, current=low
        ).result
        == "match"
    )


def test_only_two_persisted_consecutive_effective_bars_can_cross(tmp_path: Path) -> None:
    store, view = setup(tmp_path)
    first = point(store, 1, "80000")
    store.clock = lambda: NOW + timedelta(minutes=1, seconds=5)
    baseline = evaluate(
        view, tick_at=NOW + timedelta(minutes=1), checked_at=store.clock(), current=first
    )
    log = store.record_check(
        view.revision.monitor_id,
        revision=1,
        generation=1,
        tick_at=NOW + timedelta(minutes=1),
        evaluation=baseline,
    ).log
    current = store.get(view.revision.monitor_id)
    assert current is not None
    second = point(store, 2, "79999.999999999999999999")
    result = evaluate(
        current,
        tick_at=NOW + timedelta(minutes=2),
        checked_at=NOW + timedelta(minutes=2, seconds=5),
        current=second,
        previous=log,
        previous_observation=first,
    )
    assert result.result == "match" and result.observations == (first.reference, second.reference)


def test_foreign_symbol_stale_bar_and_unknown_input_do_not_create_false_hit(tmp_path: Path) -> None:
    store, view = setup(tmp_path, kind="price_threshold")
    foreign = point(store, 1, "79000", symbol="ETH-USDT-PERP")
    for current in (None, foreign, point(store, 1, "79000")):
        result = evaluate(
            view,
            tick_at=NOW + timedelta(minutes=2),
            checked_at=NOW + timedelta(minutes=2, seconds=5),
            current=current,
        )
        assert result.result == "unknown"
