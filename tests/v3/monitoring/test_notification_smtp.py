import time
from email import policy
from email.parser import BytesParser
from pathlib import Path

from pydantic import SecretStr

from packages.core_v3.monitoring.notification_config import (
    NotificationProfile,
    ResolvedTarget,
    SmtpSettings,
)
from packages.core_v3.monitoring.notification_smtp import SmtpNotificationSender
from packages.core_v3.monitoring.notification_storage import NotificationStore

from .test_checks import NOW
from .test_notification_support import notification_environment


class MailServer:
    def __init__(self):
        self.calls: list[str] = []
        self.message = b""

    def hello(self) -> None:
        self.calls.append("hello")

    def starttls(self) -> None:
        self.calls.append("tls")

    def login(self, username: str, password: str) -> None:
        assert username == "private-user" and password == "private-password"
        self.calls.append("login")

    def envelope(self, sender: str, recipient: str, notification_id: str) -> None:
        assert sender == "from@example.test" and recipient == "to@example.test"
        self.calls.append("envelope:" + notification_id)

    def data(self, message: bytes) -> int:
        self.message = message
        self.calls.append("data")
        return 250

    def close(self) -> None:
        self.calls.append("close")


async def test_tls_precedes_auth_and_one_data_uses_stable_identity_without_header_injection(
    tmp_path: Path,
) -> None:
    monitors, action_id = notification_environment(tmp_path, "email")
    intent = NotificationStore(monitors).prepare(action_id)
    target = ResolvedTarget(
        SecretStr("to@example.test"),
        credential=SecretStr("private-password"),
        sender=SecretStr("from@example.test"),
        username=SecretStr("private-user"),
    )
    profile = NotificationProfile(
        profile_id="explicit",
        revision=1,
        channel="email",
        destination_reference="TO",
        destination_sha256=target.destination_sha256,
        credential_reference="PASS",
        smtp=SmtpSettings(
            host="smtp.example.test",
            port=587,
            tls="starttls",
            sender_reference="FROM",
            username_reference="USER",
        ),
    )
    server = MailServer()
    sender = SmtpNotificationSender(lambda _settings: server, clock=lambda: NOW)
    reply = await sender.send(profile, intent, target)
    message = BytesParser(policy=policy.default).parsebytes(server.message)
    assert reply.smtp_code == 250
    assert server.calls == [
        "hello",
        "tls",
        "hello",
        "login",
        "envelope:" + intent.notification_id,
        "data",
        "close",
    ]
    assert message["Message-ID"] == f"<{intent.notification_id}@decision-hub.local>"
    assert message["X-Decision-Hub-Payload-SHA256"] == intent.payload_sha256
    plain = message.get_body(preferencelist=("plain",))
    assert plain is not None and message["Bcc"] is None
    assert plain.get_content().replace("\r\n", "\n").rstrip("\n") == intent.text.replace(
        "\r\n", "\n"
    )
    assert b"private-password" not in server.message and b"private-user" not in server.message


async def test_total_smtp_deadline_returns_unknown_and_late_transport_does_not_send_data(
    tmp_path: Path,
) -> None:
    monitors, action = notification_environment(tmp_path, "email")
    intent = NotificationStore(monitors).prepare(action)
    target = ResolvedTarget(SecretStr("to@example.test"), sender=SecretStr("from@example.test"))
    profile = NotificationProfile(
        profile_id="explicit",
        revision=1,
        channel="email",
        destination_reference="TO",
        destination_sha256=target.destination_sha256,
        smtp=SmtpSettings(host="smtp.example.test", port=465, tls="ssl", sender_reference="FROM"),
    )
    server = MailServer()

    def delayed(_settings: SmtpSettings) -> MailServer:
        time.sleep(0.1)
        return server

    sender = SmtpNotificationSender(delayed, clock=lambda: NOW, timeout_seconds=0.01)
    reply = await sender.send(profile, intent, target)
    assert reply.error == "transport_error"
    import asyncio

    await asyncio.sleep(0.15)
    assert server.calls == ["close"] and server.message == b""
