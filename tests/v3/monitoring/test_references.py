from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError

from .test_checks import NOW, assessment, environment


@pytest.mark.parametrize("attack", ["hash", "source", "bytes", "same_event"])
def test_forged_or_non_effective_observations_cannot_trigger(tmp_path: Path, attack: str) -> None:
    store, monitor_id, refs = environment(tmp_path)
    first, second = refs
    if attack == "hash":
        second = second.model_copy(update={"content_sha256": "a" * 64})
    elif attack == "source":
        second = second.model_copy(update={"source_id": "foreign"})
    elif attack == "bytes":
        path = store.artifacts.directory / second.content_sha256
        assert path.is_file()
        path.write_bytes(b"tamper")
    else:
        second = second.model_copy(update={"event_at": first.event_at})
    with pytest.raises(CoreError):
        store.record_check(
            monitor_id,
            revision=1,
            generation=1,
            tick_at=NOW + timedelta(minutes=1),
            evaluation=assessment((first, second)),
        )
    assert store.pending_actions() == () and store.read_logs(monitor_id) == ()
