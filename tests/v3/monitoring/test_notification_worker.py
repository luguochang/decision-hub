import asyncio
from pathlib import Path
from unittest.mock import patch

from packages.core_v3.monitoring.notification_channels import ChannelReply
from packages.core_v3.monitoring.notification_config import NotificationProfile, ResolvedTarget
from packages.core_v3.monitoring.notification_models import NotificationIntent
from packages.core_v3.monitoring.notification_worker import LEADER_KEY, NotificationWorker
from packages.core_v3.monitoring.notifier import Notifier
from packages.core_v3.research.run_lock import run_lock

from .test_notification_support import notification_environment
from .test_notifier import Receiver, runtime


async def test_ordinary_stop_drains_inflight_send_and_uses_independent_os_lock(
    tmp_path: Path,
) -> None:
    store, action_id, profile, target = runtime(tmp_path)
    notification_environment(tmp_path)
    action_id = next(
        action.action_id
        for action in store.monitors.pending_actions()
        if action.kind == "notification"
    )
    receiver = Receiver(store)
    started, release = asyncio.Event(), asyncio.Event()
    real_send = receiver.send

    async def delayed_send(
        profile: NotificationProfile, intent: NotificationIntent, target: ResolvedTarget
    ) -> ChannelReply:
        started.set()
        await release.wait()
        return await real_send(profile, intent, target)

    notifier = Notifier(store, (profile,), lambda _p: target, receiver)
    worker = NotificationWorker(notifier)
    with (
        patch.object(receiver, "send", side_effect=delayed_send),
        run_lock(store.db_path, "worker:condition-monitors:v1"),
        run_lock(store.db_path, "worker:research-requests"),
    ):
        task = asyncio.create_task(worker.run_forever())
        await asyncio.wait_for(started.wait(), 5)
        worker.stop()
        assert task.done() is False
        release.set()
        await asyncio.wait_for(task, 10)
    assert receiver.calls == 1
    assert store.monitors.action_events(action_id)[-1].state == "acknowledged"
    assert (
        len(
            [action for action in store.monitors.pending_actions() if action.kind == "notification"]
        )
        == 1
    )
    with run_lock(store.db_path, LEADER_KEY):
        pass
