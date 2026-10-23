from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from packages.core_v3.monitoring.models import MonitorSpec, TimeReached
from packages.core_v3.monitoring.records import ConditionEvaluation
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.research.artifacts import ArtifactStore

from .test_checks import NOW


def test_old_no_match_retry_cannot_acquire_later_trigger(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "tick.sqlite3", tmp_path / "artifacts")
    store = MonitorStore(artifacts.db_path, artifacts=artifacts, clock=lambda: NOW)
    monitor_id = str(uuid4())
    store.create(
        monitor_id,
        MonitorSpec(
            label="explicit synthetic clock",
            origin="manual_time",
            symbol="BTC-USDT-PERP",
            horizon="4h",
            condition=TimeReached(kind="time_reached", at=NOW + timedelta(minutes=2)),
            create_followup=True,
        ),
        command_id=str(uuid4()),
    )
    store.clock = lambda: NOW + timedelta(minutes=1, seconds=1)
    first_eval = ConditionEvaluation(
        result="no_match", checked_at=store.clock(), evaluation_version="synthetic"
    )
    first = store.record_check(
        monitor_id,
        revision=1,
        generation=1,
        tick_at=NOW + timedelta(minutes=1),
        evaluation=first_eval,
    )
    store.clock = lambda: NOW + timedelta(minutes=2, seconds=1)
    later = store.record_check(
        monitor_id,
        revision=1,
        generation=2,
        tick_at=NOW + timedelta(minutes=2),
        evaluation=ConditionEvaluation(
            result="match", checked_at=store.clock(), evaluation_version="synthetic"
        ),
    )
    assert later.trigger is not None and first.trigger is None
    assert (
        store.record_check(
            monitor_id,
            revision=1,
            generation=1,
            tick_at=NOW + timedelta(minutes=1),
            evaluation=first_eval,
        )
        == first
    )
