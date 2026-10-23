"""DSH 原生线协议使用合成服务，不启动旧 Host 或调用模型。"""

import asyncio
import json
import logging
from collections import deque
from typing import cast

import httpx
import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.dsh_transport import NativeDshConnection
from packages.core_v3.research.state_machine import JsonValue

ORIGIN = "http://127.0.0.1:3098"


class FakeSocket:
    def __init__(self, frames: list[dict[str, JsonValue]]) -> None:
        self.frames = deque(json.dumps(frame) for frame in frames)
        self.sent: list[dict[str, JsonValue]] = []
        self.closed = False

    async def send(self, data: str) -> None:
        self.sent.append(cast("dict[str, JsonValue]", json.loads(data)))

    async def recv(self) -> str:
        if not self.frames:
            raise OSError("synthetic socket closed")
        return self.frames.popleft()

    async def close(self) -> None:
        self.closed = True


def response(value: JsonValue, *, rpc_id: str = "rpc-1") -> dict[str, JsonValue]:
    return {"type": "server-response", "rpcId": rpc_id, "result": {"ok": True, "value": value}}


def test_rpc_uses_native_envelope_and_cookie_without_retry() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url == ORIGIN + "/api/session/create"
        assert request.headers["cookie"] == "dsh-auth=synthetic"
        assert "authorization" not in request.headers
        assert json.loads(request.content) == {
            "type": "client-request",
            "rpcId": "rpc-1",
            "method": "session/create",
            "payload": {"args": {"request": {"workspaceId": "workspace-1"}}},
        }
        return httpx.Response(200, json=response({"sessionId": "session-1"}))

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            connection = NativeDshConnection(ORIGIN, client=client, cookie="dsh-auth=synthetic")
            assert await connection.rpc(
                "session/create", {"workspaceId": "workspace-1"}, "rpc-1"
            ) == {"sessionId": "session-1"}
            await connection.aclose()
            assert not client.is_closed

    asyncio.run(scenario())
    assert len(requests) == 1


@pytest.mark.parametrize(
    "body",
    [
        response({}, rpc_id="wrong"),
        {
            "type": "server-response",
            "rpcId": "rpc-1",
            "result": {
                "ok": False,
                "error": {"code": "synthetic_failure", "message": "secret-server-detail"},
            },
        },
        response([]),
        response(None),
        {"type": "other"},
        response({"x": float("nan")}),
    ],
)
def test_rpc_invalid_or_remote_error_is_not_success(body: dict[str, JsonValue]) -> None:
    async def scenario() -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=json.dumps(body))

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            connection = NativeDshConnection(ORIGIN, client=client)
            with pytest.raises(CoreError) as caught:
                await connection.rpc("session/create", {}, "rpc-1")
            assert caught.value.code is ErrorCode.STAGE_TRANSITION_INVALID
            assert "secret-server-detail" not in str(caught.value.as_log_fields())

    asyncio.run(scenario())


def test_rpc_timeout_does_not_retry_or_expose_request_url() -> None:
    attempts = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("http://127.0.0.1:3098/?token=secret")

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(CoreError) as caught:
                await NativeDshConnection(ORIGIN, client=client).rpc("session/prompt", {}, "rpc-1")
            assert caught.value.code is ErrorCode.DSH_SESSION_TIMEOUT
            assert "secret" not in str(caught.value.as_log_fields())

    asyncio.run(scenario())
    assert attempts == 1


def test_auth_exchange_keeps_cookie_and_never_follows_token_redirect() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/":
            assert request.url.params["token"] == "synthetic-secret"
            return httpx.Response(
                303,
                headers={
                    "set-cookie": "dsh-auth=value; HttpOnly; Path=/",
                    "location": "/unsafe-redirect",
                },
            )
        assert request.headers["cookie"] == "dsh-auth=value"
        return httpx.Response(200, json=response({"accepted": True}))

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            connection = NativeDshConnection(ORIGIN, client=client)
            await connection.authenticate(ORIGIN + "/?token=synthetic-secret")
            await connection.rpc("session/cancel", {"sessionId": "s"}, "rpc-1")

    asyncio.run(scenario())
    assert seen == ["/", "/api/session/cancel"]


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "http://user:password@127.0.0.1:3098",
        ORIGIN + "/api",
        ORIGIN + "/?token=secret",
        "ftp://127.0.0.1:3098",
        ORIGIN + "/#fragment",
    ],
)
def test_native_origin_rejects_remote_credentials_or_non_origin(url: str) -> None:
    with pytest.raises(ValueError):
        NativeDshConnection(url)


def test_auth_rejects_different_authority_before_network() -> None:
    async def scenario() -> None:
        connection = NativeDshConnection(ORIGIN)
        try:
            with pytest.raises(ValueError):
                await connection.authenticate("http://localhost:3098/?token=synthetic-secret")
        finally:
            await connection.aclose()

    asyncio.run(scenario())


def test_follow_filters_other_streams_and_cleans_observation_only() -> None:
    socket = FakeSocket(
        [
            {"type": "item", "streamId": "other", "value": {"type": "snapshot", "cursor": 0}},
            {"type": "item", "streamId": "stream-1", "value": {"type": "snapshot", "cursor": 12}},
            {
                "type": "item",
                "streamId": "stream-1",
                "value": {
                    "type": "event",
                    "event": {
                        "type": "turn/end",
                        "seq": 13,
                        "data": {"reason": {"kind": "completed"}},
                    },
                },
            },
        ]
    )

    async def factory(url: str, headers: dict[str, str]) -> FakeSocket:
        assert url == "ws://127.0.0.1:3098/api/remote.mux"
        assert headers == {"Cookie": "dsh-auth=value"}
        return socket

    async def scenario() -> None:
        connection = NativeDshConnection(ORIGIN, cookie="dsh-auth=value", socket_factory=factory)
        try:
            async with connection.follow("session-1", "stream-1") as stream:
                assert await stream.recv() == {"type": "snapshot", "cursor": 12}
                assert (await stream.recv())["type"] == "event"
        finally:
            await connection.aclose()

    asyncio.run(scenario())
    assert socket.closed
    assert socket.sent == [
        {
            "type": "open",
            "streamId": "stream-1",
            "endpoint": "session/follow",
            "payload": {
                "args": {
                    "request": {
                        "address": {"kind": "session", "sessionId": "session-1"},
                        "maxMessages": 100,
                    }
                }
            },
        },
        {"type": "cancel", "streamId": "stream-1"},
    ]


@pytest.mark.parametrize(
    "frame",
    [
        {"type": "end", "streamId": "s"},
        {"type": "error", "streamId": "s", "error": {"message": "secret"}},
        {"type": "item", "streamId": "s", "value": []},
        {"type": "item", "streamId": "s", "value": {"type": "unknown"}},
    ],
)
def test_follow_ending_or_invalid_frame_is_explicit_failure(frame: dict[str, JsonValue]) -> None:
    socket = FakeSocket([frame])

    async def factory(_: str, __: dict[str, str]) -> FakeSocket:
        return socket

    async def scenario() -> None:
        connection = NativeDshConnection(ORIGIN, socket_factory=factory)
        try:
            with pytest.raises(CoreError):
                async with connection.follow("session-1", "s") as stream:
                    await stream.recv()
        finally:
            await connection.aclose()

    asyncio.run(scenario())
    assert socket.closed


def test_close_failure_preserves_body_failure_and_sanitizes_successful_exit() -> None:
    class BadCloseSocket(FakeSocket):
        async def close(self) -> None:
            raise OSError("token=synthetic-secret")

    async def factory(_: str, __: dict[str, str]) -> BadCloseSocket:
        return BadCloseSocket([])

    async def scenario(body_error: bool) -> None:
        connection = NativeDshConnection(ORIGIN, socket_factory=factory)
        try:
            with pytest.raises(CoreError) as caught:
                async with connection.follow("session-1", "s"):
                    if body_error:
                        raise CoreError(ErrorCode.EVIDENCE_INSUFFICIENT, "synthetic body failure")
            expected = (
                ErrorCode.EVIDENCE_INSUFFICIENT if body_error else ErrorCode.DSH_SESSION_CANCELLED
            )
            assert caught.value.code is expected
            assert "synthetic-secret" not in str(caught.value.as_log_fields())
        finally:
            await connection.aclose()

    asyncio.run(scenario(True))
    asyncio.run(scenario(False))


def test_auth_logs_redact_token_and_response_cookie_without_disabling_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)

    def handler(_: httpx.Request) -> httpx.Response:
        logging.getLogger("httpcore.http11").debug(
            "receive_response_headers.complete return_value=%r",
            (b"HTTP/1.1", 303, b"Redirect", [(b"Set-Cookie", b"dsh-auth=synthetic-cookie")]),
        )
        return httpx.Response(303, headers={"set-cookie": "dsh-auth=synthetic-cookie; HttpOnly"})

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            connection = NativeDshConnection(ORIGIN, client=client)
            await connection.authenticate(ORIGIN + "/?token=synthetic-token")
            logging.getLogger("httpx").info("ordinary request info remains visible")

    asyncio.run(scenario())
    assert "synthetic-token" not in caplog.text
    assert "synthetic-cookie" not in caplog.text
    assert "HTTP Request:" in caplog.text
    assert "receive_response_headers.complete" in caplog.text
    assert "ordinary request info remains visible" in caplog.text


def test_websocket_handshake_debug_log_redacts_cookie(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    async def factory(_: str, headers: dict[str, str]) -> FakeSocket:
        logging.getLogger("websockets.client").debug("> Cookie: %s", headers["Cookie"])
        return FakeSocket([])

    async def scenario() -> None:
        connection = NativeDshConnection(
            ORIGIN, cookie="dsh-auth=synthetic-cookie", socket_factory=factory
        )
        try:
            async with connection.follow("session-1", "s"):
                pass
        finally:
            await connection.aclose()

    asyncio.run(scenario())
    assert "synthetic-cookie" not in caplog.text
    assert ">" in caplog.text
