from pathlib import Path
from unittest.mock import patch

import pytest

from packages.core_v3.monitoring.notification_channels import ChannelReply
from packages.core_v3.monitoring.notification_config import NotificationProfile
from packages.core_v3.monitoring.notification_models import NotificationFact, NotificationIntent
from packages.core_v3.monitoring.notification_receipts import archive_reply
from packages.core_v3.monitoring.notification_storage import NotificationStore
from packages.core_v3.monitoring.notifier import Notifier

from .test_notifier import Receiver, runtime


class SimulatedCrash(BaseException):
    pass


async def test_crash_after_armed_is_unknown_and_new_owner_never_resends(tmp_path: Path) -> None:
    store, action_id, profile, target = runtime(tmp_path)
    receiver = Receiver(store)
    with patch.object(receiver, "send", side_effect=SimulatedCrash()):
        with pytest.raises(SimulatedCrash):
            await Notifier(store, (profile,), lambda _p: target, receiver).dispatch_once()
    intent = store.prepare(action_id)
    assert store.facts(intent.notification_id)[-1].state == "armed"
    await Notifier(store, (profile,), lambda _p: target, receiver).dispatch_once()
    assert receiver.calls == 0
    assert store.facts(intent.notification_id)[-1].state == "unknown"
    assert store.monitors.action_events(action_id)[-1].state == "unknown"


async def test_saved_receipt_then_lost_action_ack_recovers_without_external_send(
    tmp_path: Path,
) -> None:
    store, action_id, profile, target = runtime(tmp_path)
    receiver = Receiver(store)
    with patch.object(store, "settle", side_effect=SimulatedCrash()):
        with pytest.raises(SimulatedCrash):
            await Notifier(store, (profile,), lambda _p: target, receiver).dispatch_once()
    assert receiver.calls == 1
    await Notifier(
        NotificationStore(store.monitors), (profile,), lambda _p: target, receiver
    ).dispatch_once()
    assert receiver.calls == 1
    assert store.monitors.action_events(action_id)[-1].state == "acknowledged"
    assert store.delivered(store.prepare(action_id).notification_id) is True


async def test_artifact_saved_before_fact_commit_is_recovered_without_second_send(
    tmp_path: Path,
) -> None:
    store, action_id, profile, target = runtime(tmp_path)
    receiver = Receiver(store)

    def interrupted(
        intent: NotificationIntent,
        profile: NotificationProfile,
        reply: ChannelReply,
        *,
        destination: str,
        secrets: tuple[str, ...] = (),
    ) -> NotificationFact:
        archive_reply(
            store.monitors.artifacts,
            intent,
            profile,
            reply,
            now=store.monitors.clock(),
            destination=destination,
            secrets=secrets,
        )
        raise SimulatedCrash()

    with patch.object(store, "record_reply", side_effect=interrupted):
        with pytest.raises(SimulatedCrash):
            await Notifier(store, (profile,), lambda _p: target, receiver).dispatch_once()
    assert store.facts(store.prepare(action_id).notification_id)[-1].state == "armed"
    await Notifier(
        NotificationStore(store.monitors), (profile,), lambda _p: target, receiver
    ).dispatch_once()
    assert (
        receiver.calls == 1 and store.monitors.action_events(action_id)[-1].state == "acknowledged"
    )
