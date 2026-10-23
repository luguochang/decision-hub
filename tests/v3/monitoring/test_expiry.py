from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.models import MonitorSpec

from .test_checks import NOW, assessment, environment
from .test_models import manual_spec


def test_monitor_expiry_requires_aware_clock() -> None:
    with pytest.raises(ValidationError):
        MonitorSpec.model_validate({**manual_spec(), "expires_at": NOW.replace(tzinfo=None)})
    parsed = MonitorSpec.model_validate({**manual_spec(), "expires_at": NOW + timedelta(minutes=2)})
    assert parsed.expires_at == NOW + timedelta(minutes=2)


def test_expiry_boundary_cannot_create_trigger_and_is_logged_as_expired(tmp_path: Path) -> None:
    store, monitor_id, refs = environment(tmp_path)
    spec = MonitorSpec.model_validate({**manual_spec(), "expires_at": NOW + timedelta(minutes=2)})
    store.clock = lambda: NOW + timedelta(minutes=1)
    store.revise(
        monitor_id, spec, expected_revision=1, expected_generation=1, command_id=str(uuid4())
    )
    store.clock = lambda: NOW + timedelta(minutes=2)
    with pytest.raises(CoreError):
        store.record_check(
            monitor_id,
            revision=2,
            generation=2,
            tick_at=NOW + timedelta(minutes=2),
            evaluation=assessment(refs),
        )
    saved = store.record_check(
        monitor_id,
        revision=2,
        generation=2,
        tick_at=NOW + timedelta(minutes=2),
        evaluation=assessment(refs, "expired"),
    )
    assert saved.trigger is None and store.pending_actions() == ()
    view = store.get(monitor_id)
    assert view is not None and view.status == "expired"


def test_expired_result_before_declared_expiry_is_rejected(tmp_path: Path) -> None:
    store, monitor_id, refs = environment(tmp_path)
    with pytest.raises(CoreError):
        store.record_check(
            monitor_id,
            revision=1,
            generation=1,
            tick_at=NOW + timedelta(minutes=1),
            evaluation=assessment(refs, "expired"),
        )
    assert store.read_logs(monitor_id) == ()
