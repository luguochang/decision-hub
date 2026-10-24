"""stdlib SMTP单收件人单次DATA；TLS必需，认证内容不被记录。"""

import asyncio
import math
import smtplib
import ssl
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.message import EmailMessage
from email.policy import SMTP
from typing import Protocol, TypeVar

from packages.core_v3.monitoring.notification_channels import ChannelReply
from packages.core_v3.monitoring.notification_config import (
    NotificationProfile,
    ResolvedTarget,
    SmtpSettings,
    validate_target,
)
from packages.core_v3.monitoring.notification_models import NotificationIntent

T = TypeVar("T")


def _bounded[T](deadline: float, operation: Callable[[], T]) -> T:
    if time.monotonic() >= deadline:
        raise TimeoutError("notification_smtp_deadline")
    return operation()


class SmtpTransport(Protocol):
    def hello(self) -> None: ...
    def starttls(self) -> None: ...
    def login(self, username: str, password: str) -> None: ...
    def envelope(self, sender: str, recipient: str, notification_id: str) -> None: ...
    def data(self, message: bytes) -> int: ...
    def close(self) -> None: ...


class _SmtpConnection:
    def __init__(self, settings: SmtpSettings):
        self.deadline = time.monotonic() + 20
        context = ssl.create_default_context()
        self.client = (
            smtplib.SMTP_SSL(settings.host, settings.port, timeout=5, context=context)
            if settings.tls == "ssl"
            else smtplib.SMTP(settings.host, settings.port, timeout=5)
        )
        self.client.set_debuglevel(0)

    def _phase(self, operation: Callable[[], T]) -> T:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("notification_smtp_deadline")
        if self.client.sock is not None:
            self.client.sock.settimeout(min(5, remaining))
        return operation()

    def hello(self) -> None:
        code, _ = self._phase(self.client.ehlo)
        if code != 250:
            raise smtplib.SMTPHeloError(code, b"notification_smtp_hello_rejected")

    def starttls(self) -> None:
        self._phase(lambda: self.client.starttls(context=ssl.create_default_context()))

    def login(self, username: str, password: str) -> None:
        self._phase(lambda: self.client.login(username, password))

    def envelope(self, sender: str, recipient: str, notification_id: str) -> None:
        options = ("ENVID=" + notification_id, "RET=HDRS") if self.client.has_extn("dsn") else ()
        code, _ = self._phase(lambda: self.client.mail(sender, options))
        if code != 250:
            raise smtplib.SMTPSenderRefused(code, b"notification_sender_rejected", "[redacted]")
        code, _ = self._phase(lambda: self.client.rcpt(recipient))
        if code not in (250, 251):
            raise smtplib.SMTPResponseException(code, b"notification_recipient_rejected")

    def data(self, message: bytes) -> int:
        code, _ = self._phase(lambda: self.client.data(message))
        return code

    def close(self) -> None:
        self.client.close()


def email_message(intent: NotificationIntent, target: ResolvedTarget) -> bytes:
    assert target.sender is not None
    message = EmailMessage(policy=SMTP)
    message["From"], message["To"] = (
        target.sender.get_secret_value(),
        target.destination.get_secret_value(),
    )
    message["Subject"] = intent.title
    message["Message-ID"] = f"<{intent.notification_id}@decision-hub.local>"
    message["X-Decision-Hub-Payload-SHA256"] = intent.payload_sha256
    message.set_content(intent.text)
    message.add_alternative(intent.html, subtype="html")
    return message.as_bytes()


class SmtpNotificationSender:
    def __init__(
        self,
        factory: Callable[[SmtpSettings], SmtpTransport] = _SmtpConnection,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        timeout_seconds: float = 20,
    ):
        self.factory, self.clock = factory, clock
        if (
            type(timeout_seconds) not in (int, float)
            or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 20
        ):
            raise ValueError("notification_smtp_timeout_invalid")
        self.timeout_seconds = timeout_seconds

    def _send(
        self,
        profile: NotificationProfile,
        intent: NotificationIntent,
        target: ResolvedTarget,
        deadline: float,
    ) -> ChannelReply:
        validate_target(profile, target)
        assert profile.smtp is not None and target.sender is not None
        server: SmtpTransport | None = None
        try:
            server = self.factory(profile.smtp)
            _bounded(deadline, server.hello)
            if profile.smtp.tls == "starttls":
                _bounded(deadline, server.starttls)
                _bounded(deadline, server.hello)
            if target.username is not None:
                assert target.credential is not None
                username, credential = (
                    target.username.get_secret_value(),
                    target.credential.get_secret_value(),
                )
                _bounded(
                    deadline,
                    lambda: server.login(username, credential),
                )
            sender, recipient = (
                target.sender.get_secret_value(),
                target.destination.get_secret_value(),
            )
            _bounded(
                deadline,
                lambda: server.envelope(
                    sender,
                    recipient,
                    intent.notification_id,
                ),
            )
            return ChannelReply(
                self.clock(),
                smtp_code=_bounded(deadline, lambda: server.data(email_message(intent, target))),
            )
        except smtplib.SMTPResponseException:
            return ChannelReply(self.clock(), error="send_rejected")
        except (OSError, smtplib.SMTPException):
            return ChannelReply(self.clock(), error="transport_error")
        finally:
            if server is not None:
                server.close()

    async def send(
        self, profile: NotificationProfile, intent: NotificationIntent, target: ResolvedTarget
    ) -> ChannelReply:
        deadline = time.monotonic() + self.timeout_seconds
        try:
            async with asyncio.timeout(self.timeout_seconds):
                return await asyncio.to_thread(self._send, profile, intent, target, deadline)
        except TimeoutError:
            return ChannelReply(self.clock(), error="transport_error")
