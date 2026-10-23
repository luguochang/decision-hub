from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest

from packages.core_v3.monitoring.followup_dispatch import FollowupDispatcher
from packages.core_v3.research.request_queue import RequestStore

from .test_outbox import triggered


class SimulatedCrash(BaseException):
    pass


def test_enqueue_ack_loss_reconciles_same_uuid_and_leaves_notification_pending(
    tmp_path: Path,
) -> None:
    store = triggered(tmp_path)
    requests = RequestStore(store.db_path, clock=store.clock)
    owner = str(uuid4())
    action = next(item for item in store.pending_actions() if item.kind == "followup")
    original = requests.enqueue

    def crash_after_enqueue(request_id: str, symbol: str, horizon: str) -> None:
        original(request_id, symbol, horizon)
        raise SimulatedCrash()

    with patch.object(requests, "enqueue", side_effect=crash_after_enqueue):
        with pytest.raises(SimulatedCrash):
            FollowupDispatcher(store, requests, owner=owner).dispatch()
    assert action.request_id is not None
    row = requests.get(action.request_id)
    assert row is not None
    assert store.action_events(action.action_id)[-1].state == "armed"
    assert FollowupDispatcher(store, requests, owner=str(uuid4())).dispatch() == 1
    assert requests.get(action.request_id) == row
    assert store.action_events(action.action_id)[-1].state == "acknowledged"
    assert [item.kind for item in store.pending_actions()] == ["notification"]
    assert FollowupDispatcher(store, requests, owner=str(uuid4())).dispatch() == 0


def test_conflicting_existing_request_is_failed_without_replacing_or_new_uuid(
    tmp_path: Path,
) -> None:
    store = triggered(tmp_path)
    requests = RequestStore(store.db_path, clock=store.clock)
    action = next(item for item in store.pending_actions() if item.kind == "followup")
    assert action.request_id is not None
    original, _ = requests.enqueue(action.request_id, "ETH-USDT-PERP", action.horizon)
    assert FollowupDispatcher(store, requests, owner=str(uuid4())).dispatch() == 0
    assert requests.get(action.request_id) == original
    assert store.action_events(action.action_id)[-1].state == "failed"
