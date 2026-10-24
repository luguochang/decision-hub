import json
import logging
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from packages.core_v3.monitoring.notification_config import NotificationProfile, ResolvedTarget
from packages.core_v3.monitoring.notification_http import HttpNotificationSender
from packages.core_v3.monitoring.notification_storage import NotificationStore

from .test_checks import NOW
from .test_notification_support import notification_environment


async def test_http_redirect_is_not_followed_even_if_injected_client_enables_it(
    tmp_path: Path,
) -> None:
    monitors, action_id = notification_environment(tmp_path)
    intent = NotificationStore(monitors).prepare(action_id)
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert json.loads(request.content)["notification_id"] == intent.notification_id
        return httpx.Response(302, headers={"location": "https://foreign.test/leak"})

    target = ResolvedTarget(SecretStr("https://receiver.test/hook"))
    profile = NotificationProfile(
        profile_id="explicit",
        revision=1,
        channel="webhook",
        destination_reference="DEST",
        destination_sha256=target.destination_sha256,
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=True
    ) as client:
        sender = HttpNotificationSender(client, clock=lambda: NOW)
        reply = await sender.send(profile, intent, target)
        await sender.aclose()
        assert client.is_closed is False
    assert reply.status == 302 and len(calls) == 1


async def test_telegram_token_url_and_auth_are_redacted_and_failure_is_typed(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monitors, action_id = notification_environment(tmp_path, "telegram")
    intent = NotificationStore(monitors).prepare(action_id)
    token = "123456:synthetic_PRIVATE_credential"
    target = ResolvedTarget(SecretStr("-1001234"), credential=SecretStr(token))
    profile = NotificationProfile(
        profile_id="explicit",
        revision=1,
        channel="telegram",
        destination_reference="CHAT",
        destination_sha256=target.destination_sha256,
        credential_reference="BOT",
    )
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.path.endswith("/sendMessage")
        assert json.loads(request.content) == {"chat_id": "-1001234", "text": intent.text}
        return httpx.Response(200, json={"ok": False})

    caplog.set_level(logging.DEBUG)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        sender = HttpNotificationSender(client, clock=lambda: NOW)
        reply = await sender.send(profile, intent, target)
    assert reply.status == 200 and calls == 1
    assert token not in caplog.text and "/bot" + token not in caplog.text
    assert "HTTP Request" in caplog.text

    def unavailable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("https://api.telegram.org/bot" + token, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(unavailable)) as client:
        reply = await HttpNotificationSender(client, clock=lambda: NOW).send(
            profile, intent, target
        )
    assert reply.error == "transport_error" and reply.body == b"" and token not in repr(reply)


async def test_encoded_private_webhook_url_is_not_exposed_by_httpx_info(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    monitors, action = notification_environment(tmp_path)
    intent = NotificationStore(monitors).prepare(action)
    target = ResolvedTarget(
        SecretStr("https://receiver.test/private path?credential=synthetic secret")
    )
    profile = NotificationProfile(
        profile_id="explicit",
        revision=1,
        channel="webhook",
        destination_reference="URL",
        destination_sha256=target.destination_sha256,
    )
    caplog.set_level(logging.INFO)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200))
    ) as client:
        await HttpNotificationSender(client, clock=lambda: NOW).send(profile, intent, target)
    assert "synthetic%20secret" not in caplog.text and "private%20path" not in caplog.text
