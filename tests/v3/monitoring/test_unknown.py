from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.models import MonitorSpec

from .test_checks import NOW, assessment, environment
from .test_models import manual_spec


def test_unconnected_event_is_unknown_rather_than_match_or_false(tmp_path: Path) -> None:
    store, monitor_id, refs = environment(tmp_path)
    event = MonitorSpec.model_validate(
        {
            **manual_spec(),
            "origin": "event",
            "condition": {
                "kind": "event_phase",
                "event_id": "synthetic",
                "pack_id": "cpi-v1",
                "family": "CPI",
                "phase": "release",
            },
        }
    )
    store.revise(
        monitor_id, event, expected_revision=1, expected_generation=1, command_id=str(uuid4())
    )
    store.clock = lambda: NOW + timedelta(minutes=3)
    for result in ("match", "no_match"):
        with pytest.raises(CoreError):
            store.record_check(
                monitor_id,
                revision=2,
                generation=2,
                tick_at=NOW + timedelta(minutes=2),
                evaluation=assessment(refs, result),
            )
    saved = store.record_check(
        monitor_id,
        revision=2,
        generation=2,
        tick_at=NOW + timedelta(minutes=2),
        evaluation=assessment((), "unknown"),
    )
    assert saved.trigger is None and store.pending_actions() == ()


def test_duplicate_tick_still_requires_strict_generation(tmp_path: Path) -> None:
    store, monitor_id, refs = environment(tmp_path)
    store.record_check(
        monitor_id,
        revision=1,
        generation=1,
        tick_at=NOW + timedelta(minutes=1),
        evaluation=assessment(refs),
    )
    with pytest.raises(CoreError):
        store.record_check(
            monitor_id,
            revision=1,
            generation=True,
            tick_at=NOW + timedelta(minutes=1),
            evaluation=assessment(refs),
        )
