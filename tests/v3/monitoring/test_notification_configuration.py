from pathlib import Path

from pydantic import SecretStr

from packages.core_v3.monitoring.notification_config import NotificationProfile, ResolvedTarget
from packages.core_v3.monitoring.notifier import Notifier

from .test_notifier import Receiver, runtime


async def test_invalid_destination_is_blocked_before_armed_or_sender(tmp_path: Path) -> None:
    store, action_id, profile, _target = runtime(tmp_path)
    invalid = ResolvedTarget(SecretStr("https://user:password@receiver.test/explicit"))
    profile = NotificationProfile.model_validate(
        {**profile.model_dump(mode="python"), "destination_sha256": invalid.destination_sha256}
    )
    receiver = Receiver(store)
    assert (
        await Notifier(store, (profile,), lambda _profile: invalid, receiver).dispatch_once() == 0
    )
    intent = store.prepare(action_id)
    assert receiver.calls == 0
    assert store.facts(intent.notification_id)[-1].state == "blocked_config"
    assert store.monitors.action_events(action_id)[-1].state == "pending"


async def test_pinned_profile_cannot_change_after_blocked_configuration(tmp_path: Path) -> None:
    store, action_id, profile, target = runtime(tmp_path)
    receiver = Receiver(store)

    def missing(_profile: NotificationProfile) -> ResolvedTarget:
        raise LookupError("synthetic secret")

    assert await Notifier(store, (profile,), missing, receiver).dispatch_once() == 0
    changed = NotificationProfile.model_validate(
        {**profile.model_dump(mode="python"), "ack_contract": None}
    )
    assert await Notifier(store, (changed,), lambda _profile: target, receiver).dispatch_once() == 0
    assert receiver.calls == 0
    assert store.monitors.action_events(action_id)[-1].state == "pending"


async def test_header_injection_in_credential_is_blocked_before_sender(tmp_path: Path) -> None:
    store, action_id, profile, target = runtime(tmp_path)
    profile = NotificationProfile.model_validate(
        {**profile.model_dump(mode="python"), "credential_reference": "AUTH"}
    )
    invalid = ResolvedTarget(target.destination, credential=SecretStr("secret\r\nHeader: injected"))
    receiver = Receiver(store)
    assert await Notifier(store, (profile,), lambda _p: invalid, receiver).dispatch_once() == 0
    assert receiver.calls == 0 and store.monitors.action_events(action_id)[-1].state == "pending"
