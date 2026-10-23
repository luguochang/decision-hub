from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.models import MonitorSpec

from .test_checks import NOW, assessment, environment
from .test_models import manual_spec


def test_late_old_tick_cannot_be_appended_after_newer_check(tmp_path: Path) -> None:
    store, monitor_id, refs = environment(tmp_path)
    store.record_check(
        monitor_id,
        revision=1,
        generation=1,
        tick_at=NOW + timedelta(minutes=2),
        evaluation=assessment(refs, "no_match"),
    )
    with pytest.raises(CoreError):
        store.record_check(
            monitor_id,
            revision=1,
            generation=2,
            tick_at=NOW + timedelta(minutes=1),
            evaluation=assessment(refs, "no_match"),
        )
    assert len(store.read_logs(monitor_id)) == 1


def test_revision_clock_cannot_regress_behind_previous_revision(tmp_path: Path) -> None:
    store, monitor_id, _ = environment(tmp_path)
    store.clock = lambda: NOW - timedelta(seconds=1)
    with pytest.raises(CoreError):
        store.revise(
            monitor_id,
            MonitorSpec.model_validate(manual_spec()),
            expected_revision=1,
            expected_generation=1,
            command_id=str(uuid4()),
        )
    assert store.get_revision(monitor_id, 2) is None
