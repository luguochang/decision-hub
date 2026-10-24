import json
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import SecretStr

from packages.core_v3.monitoring.notification_channels import ChannelReply
from packages.core_v3.monitoring.notification_config import NotificationProfile, ResolvedTarget
from packages.core_v3.monitoring.notification_models import NotificationIntent
from packages.core_v3.monitoring.notification_storage import NotificationStore
from packages.core_v3.monitoring.notifier import Notifier

from .test_checks import NOW
from .test_notification_support import notification_environment


class Receiver:
    def __init__(self, store: NotificationStore):
        self.store = store
        self.calls = 0

    async def send(
        self, profile: NotificationProfile, intent: NotificationIntent, target: ResolvedTarget
    ) -> ChannelReply:
        self.calls += 1
        assert self.store.monitors.action_events(intent.action.action_id)[-1].state == "armed"
        assert self.store.facts(intent.notification_id)[-1].state == "armed"
        self.store.monitors.clock = lambda: NOW + timedelta(seconds=7)
        ack = {
            "schema_version": 1,
            "notification_id": intent.notification_id,
            "payload_sha256": intent.payload_sha256,
            "received": True,
            "received_at": (NOW + timedelta(seconds=6)).isoformat(),
            "receipt_id": "96f68567-28a4-4c1b-885c-edbd751f6886",
        }
        return ChannelReply(NOW + timedelta(seconds=6), status=200, body=json.dumps(ack).encode())


def runtime(tmp_path: Path):
    monitors, action_id = notification_environment(tmp_path)
    store = NotificationStore(monitors)
    target = ResolvedTarget(SecretStr("https://receiver.test/explicit"))
    profile = NotificationProfile(
        profile_id="explicit",
        revision=1,
        channel="webhook",
        destination_reference="TARGET",
        destination_sha256=target.destination_sha256,
        ack_contract="notification_ack_v1",
    )
    return store, action_id, profile, target


async def test_single_send_observes_armed_then_persists_real_ack_and_never_resends(
    tmp_path: Path,
) -> None:
    store, action_id, profile, target = runtime(tmp_path)
    receiver = Receiver(store)
    notifier = Notifier(store, (profile,), lambda _profile: target, receiver)
    assert await notifier.dispatch_once() == 1
    intent = store.prepare(action_id)
    assert store.delivered(intent.notification_id) is True
    assert store.monitors.action_events(action_id)[-1].state == "acknowledged"
    assert await notifier.dispatch_once() == 0 and receiver.calls == 1
    assert NotificationStore(store.monitors).delivered(intent.notification_id) is True


async def test_missing_credential_blocks_without_arming_then_same_profile_can_resume(
    tmp_path: Path,
) -> None:
    store, action_id, profile, target = runtime(tmp_path)
    receiver = Receiver(store)

    def unavailable(_profile: NotificationProfile) -> ResolvedTarget:
        raise LookupError("synthetic_secret_must_not_be_recorded")

    assert await Notifier(store, (profile,), unavailable, receiver).dispatch_once() == 0
    intent = store.prepare(action_id)
    assert store.facts(intent.notification_id)[-1].state == "blocked_config"
    assert store.monitors.action_events(action_id)[-1].state == "pending"
    assert receiver.calls == 0
    assert await Notifier(store, (profile,), lambda _profile: target, receiver).dispatch_once() == 1
    assert receiver.calls == 1


async def test_saved_ack_original_tamper_is_visible_and_never_converted_to_delivery(
    tmp_path: Path,
) -> None:
    from packages.core_v3.errors import CoreError, ErrorCode

    store, action_id, profile, target = runtime(tmp_path)
    assert (
        await Notifier(store, (profile,), lambda _p: target, Receiver(store)).dispatch_once() == 1
    )
    intent = store.prepare(action_id)
    reference = store.facts(intent.notification_id)[-1].receipt
    assert reference is not None
    (store.monitors.artifacts.directory / reference.content_sha256).write_bytes(
        b"tampered actual response"
    )
    with pytest.raises(CoreError) as invalid:
        store.delivered(intent.notification_id)
    assert invalid.value.code is ErrorCode.REPLAY_MISMATCH
