from pathlib import Path
from uuid import uuid4

import pytest

from packages.core_v3.errors import CoreError

from .test_notifier import runtime


def test_t503_outbox_cannot_acknowledge_an_arbitrary_hash_without_saved_receipt(
    tmp_path: Path,
) -> None:
    store, action_id, profile, _target = runtime(tmp_path)
    intent = store.prepare(action_id)
    owner = str(uuid4())
    store.arm(intent, profile, owner)
    with pytest.raises(CoreError):
        store.monitors.append_action_event(
            action_id, expected_seq=1, state="acknowledged", owner=owner, receipt_sha256="b" * 64
        )
    assert store.monitors.action_events(action_id)[-1].state == "armed"


def test_changed_intent_body_cannot_be_armed_using_original_identity(tmp_path: Path) -> None:
    store, action_id, profile, _target = runtime(tmp_path)
    intent = store.prepare(action_id)
    altered = intent.model_copy(update={"text": "not the persisted notification"})
    with pytest.raises(CoreError):
        store.arm(altered, profile, str(uuid4()))
    assert store.monitors.action_events(action_id)[-1].state == "pending"
