"""受控单次POST；认证路由不进入cassette、日志或持久异常。"""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime

import httpx

from packages.core_v3.monitoring.notification_channels import ChannelReply
from packages.core_v3.monitoring.notification_config import (
    NotificationProfile,
    ResolvedTarget,
    validate_target,
)
from packages.core_v3.monitoring.notification_models import NotificationIntent
from packages.core_v3.research.dsh_wire import redact_transport_logs


class HttpNotificationSender:
    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self.client = (
            client
            if client is not None
            else httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False)
        )
        self._owned, self.clock = client is None, clock

    async def aclose(self) -> None:
        if self._owned:
            await self.client.aclose()

    async def send(
        self, profile: NotificationProfile, intent: NotificationIntent, target: ResolvedTarget
    ) -> ChannelReply:
        validate_target(profile, target)
        headers: dict[str, str] = {}
        if profile.channel == "telegram":
            assert target.credential is not None
            url = (
                "https://api.telegram.org/bot"
                + target.credential.get_secret_value()
                + "/sendMessage"
            )
            payload = {"chat_id": target.destination.get_secret_value(), "text": intent.text}
        elif profile.channel == "webhook":
            url = target.destination.get_secret_value()
            payload = intent.payload
            if target.credential is not None:
                headers["Authorization"] = "Bearer " + target.credential.get_secret_value()
        else:
            raise ValueError("notification_http_channel_invalid")
        redactions = (
            (str(httpx.URL(url)), "[notification-endpoint]"),
            (url, "[notification-endpoint]"),
            *((x, "[credential]") for x in target.secrets),
        )
        with redact_transport_logs(redactions):
            try:
                async with asyncio.timeout(5):
                    response = await self.client.post(
                        url, json=payload, headers=headers, follow_redirects=False, timeout=5
                    )
            except (httpx.HTTPError, TimeoutError):
                return ChannelReply(self.clock(), error="transport_error")
        return ChannelReply(self.clock(), status=response.status_code, body=response.content)
