from pathlib import Path
from uuid import uuid4

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.models import MonitorSpec
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.research.artifacts import ArtifactStore

from .test_models import manual_spec


def make_store(tmp_path: Path) -> MonitorStore:
    artifacts = ArtifactStore(tmp_path / "monitor.sqlite3", tmp_path / "artifacts")
    return MonitorStore(artifacts.db_path, artifacts=artifacts)


def test_manual_create_command_is_idempotent_and_reopens(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    monitor_id, command_id = str(uuid4()), str(uuid4())
    spec = MonitorSpec.model_validate(manual_spec())
    first = store.create(monitor_id, spec, command_id=command_id)
    assert store.create(monitor_id, spec, command_id=command_id) == first
    assert first.spec.source_report is None
    reopened = make_store(tmp_path).get(monitor_id)
    assert reopened is not None and reopened.revision == first
    assert len(store.list()) == 1
    with pytest.raises(CoreError):
        store.create(
            monitor_id, spec.model_copy(update={"label": "different"}), command_id=command_id
        )
    with pytest.raises(CoreError):
        store.create(monitor_id, spec, command_id=str(uuid4()))


def test_revision_cas_command_retry_and_disable_do_not_rewrite_history(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    monitor_id = str(uuid4())
    original = store.create(
        monitor_id, MonitorSpec.model_validate(manual_spec()), command_id=str(uuid4())
    )
    command = str(uuid4())
    changed = original.spec.model_copy(update={"label": "new label"})
    revised = store.revise(
        monitor_id, changed, expected_revision=1, expected_generation=1, command_id=command
    )
    assert revised.revision == revised.generation == 2
    assert (
        store.revise(
            monitor_id, changed, expected_revision=1, expected_generation=1, command_id=command
        )
        == revised
    )
    with pytest.raises(CoreError):
        store.disable(
            monitor_id, expected_revision=1, expected_generation=1, command_id=str(uuid4())
        )
    disabled = store.disable(
        monitor_id, expected_revision=2, expected_generation=2, command_id=str(uuid4())
    )
    assert disabled.revision == 3 and disabled.spec.enabled is False
    view = store.get(monitor_id)
    assert view is not None and view.status == "disabled"
    assert store.get_revision(monitor_id, 1) == original
