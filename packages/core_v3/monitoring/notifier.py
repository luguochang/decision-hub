"""通知仅发送一次，先有持久armed事实，再执行可注入渠道。"""

import logging
from collections.abc import Callable, Sequence
from typing import Protocol
from uuid import uuid4

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.notification_channels import ChannelReply
from packages.core_v3.monitoring.notification_config import (
    NotificationProfile,
    ResolvedTarget,
    validate_target,
)
from packages.core_v3.monitoring.notification_models import NotificationIntent
from packages.core_v3.monitoring.notification_storage import NotificationStore

logger = logging.getLogger(__name__)


class NotificationSender(Protocol):
    async def send(
        self, profile: NotificationProfile, intent: NotificationIntent, target: ResolvedTarget
    ) -> ChannelReply: ...


class Notifier:
    def __init__(
        self,
        store: NotificationStore,
        profiles: Sequence[NotificationProfile],
        resolver: Callable[[NotificationProfile], ResolvedTarget],
        sender: NotificationSender,
    ):
        self.store, self.resolver, self.sender = store, resolver, sender
        self.profiles = tuple(
            NotificationProfile.model_validate(x.model_dump(mode="python", warnings="error"))
            for x in profiles
        )
        if len({(x.channel, x.profile_id, x.revision) for x in self.profiles}) != len(
            self.profiles
        ):
            raise ValueError("notification_profile_duplicate")
        self.owner = str(uuid4())

    async def _send(self, intent: NotificationIntent) -> bool:
        profile = next((x for x in self.profiles if x.target == intent.action.target), None)
        if profile is None:
            self.store.block(intent, None, "profile_missing")
            return False
        try:
            target = self.resolver(profile)
            validate_target(profile, target)
        except (LookupError, ValueError):
            self.store.block(intent, profile, "credentials_unavailable")
            return False
        if target.destination_sha256 != profile.destination_sha256:
            self.store.block(intent, profile, "destination_mismatch")
            return False
        if any(value in intent.text for value in target.secrets if value):
            self.store.block(intent, profile, "payload_contains_secret")
            return False
        self.store.arm(intent, profile, self.owner)
        reply = await self.sender.send(profile, intent, target)
        fact = self.store.record_reply(
            intent,
            profile,
            reply,
            destination=target.destination.get_secret_value(),
            secrets=target.secrets,
        )
        self.store.settle(intent, fact)
        return True

    async def dispatch_once(self, *, limit: int = 64) -> int:
        if type(limit) is not int or not 1 <= limit <= 256:
            raise ValueError("单轮提醒数量须为1至256。")
        from packages.core_v3.monitoring.notification_recovery import recover_all

        recover_all(self.store, limit)
        count = 0
        actions = [x for x in self.store.monitors.pending_actions() if x.kind == "notification"]
        for action in actions[:limit]:
            try:
                count += await self._send(self.store.prepare(action.action_id))
            except CoreError as error:
                logger.error(
                    "notification_not_dispatched",
                    extra={
                        "action_id": action.action_id,
                        "error_code": error.code.value,
                        "exception_type": type(error).__name__,
                    },
                )
        return count
