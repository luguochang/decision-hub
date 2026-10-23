"""独立 DSH Host 的原生 RPC 与 mux follow；不重试模型副作用。"""

import json
import re
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from urllib.parse import parse_qs, urlsplit

import httpx
from websockets.exceptions import ConnectionClosed, WebSocketException

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.dsh_protocol import DshStream
from packages.core_v3.research.dsh_wire import (
    NativeDshStream,
    SocketFactory,
    decode_object,
    json_object,
    open_socket,
    protocol_error,
    redact_transport_logs,
)
from packages.core_v3.research.state_machine import JsonValue


def _origin(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("DSH 必须使用不含凭据的独立本机 origin。")
    return f"{parsed.scheme}://{parsed.netloc}"


class NativeDshConnection:
    """注入的 HTTP 客户端由调用者关闭；默认客户端绕过系统代理。"""

    def __init__(
        self,
        origin: str,
        *,
        client: httpx.AsyncClient | None = None,
        socket_factory: SocketFactory = open_socket,
        cookie: str | None = None,
    ) -> None:
        self.origin = _origin(origin)
        self._owns_client = client is None
        self._client = client if client is not None else httpx.AsyncClient(trust_env=False)
        self._socket_factory = socket_factory
        self._cookie = cookie

    def _headers(self) -> dict[str, str]:
        return {} if self._cookie is None else {"Cookie": self._cookie}

    async def authenticate(self, launch_url: str) -> None:
        parsed = urlsplit(launch_url)
        if (
            f"{parsed.scheme}://{parsed.netloc}" != self.origin
            or parsed.path not in {"", "/"}
            or parsed.fragment
            or set(parse_qs(parsed.query)) != {"token"}
            or len(parse_qs(parsed.query)["token"]) != 1
        ):
            raise ValueError("DSH 登录地址必须属于同一本机 origin 的根路径。")
        try:
            redactions = (
                (launch_url, self.origin + "/?token=[redacted]"),
                (parse_qs(parsed.query)["token"][0], "[redacted]"),
            )
            with redact_transport_logs(redactions):
                response = await self._client.get(launch_url, follow_redirects=False)
        except httpx.HTTPError:
            raise CoreError(ErrorCode.DSH_SESSION_TIMEOUT, "DSH 身份验证连接未完成。") from None
        cookie = response.headers.get("set-cookie", "").split(";", 1)[0]
        if response.status_code != 303 or "=" not in cookie or not cookie.partition("=")[2]:
            raise protocol_error("authentication_rejected")
        self._cookie = cookie

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        if re.fullmatch(r"[a-z][a-z-]*/[a-z][a-z-]*", method) is None or not rpc_id:
            raise ValueError("DSH RPC 方法和请求标识无效。")
        envelope: dict[str, JsonValue] = {
            "type": "client-request",
            "rpcId": rpc_id,
            "method": method,
            "payload": {"args": {"request": json_object(request)}},
        }
        try:
            response = await self._client.post(
                f"{self.origin}/api/{method}",
                json=envelope,
                headers=self._headers(),
                follow_redirects=False,
            )
        except httpx.HTTPError:
            raise CoreError(ErrorCode.DSH_SESSION_TIMEOUT, "DSH 请求受理情况尚未确认。") from None
        if not response.is_success:
            raise protocol_error("rpc_http_failure")
        body = decode_object(response.content)
        if body.get("type") != "server-response" or body.get("rpcId") != rpc_id:
            raise protocol_error("rpc_identity_mismatch")
        result = json_object(body.get("result"))
        if result.get("ok") is not True:
            raise protocol_error("rpc_rejected")
        return json_object(result.get("value"))

    @asynccontextmanager
    async def follow(self, session_id: str, stream_id: str) -> AsyncGenerator[DshStream]:
        if not session_id or not stream_id:
            raise ValueError("DSH 会话和事件流标识不能为空。")
        url = self.origin.replace("http", "ws", 1) + "/api/remote.mux"
        try:
            with redact_transport_logs(((self._cookie or "", "[redacted]"),)):
                socket = await self._socket_factory(url, self._headers())
        except (OSError, TimeoutError, WebSocketException):
            raise CoreError(ErrorCode.DSH_SESSION_TIMEOUT, "DSH 事件连接未建立。") from None
        try:
            await socket.send(
                json.dumps(
                    {
                        "type": "open",
                        "streamId": stream_id,
                        "endpoint": "session/follow",
                        "payload": {
                            "args": {
                                "request": {
                                    "address": {"kind": "session", "sessionId": session_id},
                                    "maxMessages": 100,
                                }
                            }
                        },
                    }
                )
            )
            yield NativeDshStream(socket, stream_id)
        except (OSError, TimeoutError, ConnectionClosed):
            raise CoreError(ErrorCode.DSH_SESSION_CANCELLED, "DSH 事件连接已关闭。") from None
        finally:
            # 取消观察与取消模型是不同操作，清理失败不能覆盖原始业务异常。
            active_error = sys.exception()
            with suppress(OSError, TimeoutError, WebSocketException):
                await socket.send(json.dumps({"type": "cancel", "streamId": stream_id}))
            try:
                await socket.close()
            except (OSError, TimeoutError, WebSocketException):
                if active_error is None:
                    raise CoreError(
                        ErrorCode.DSH_SESSION_CANCELLED, "DSH 事件连接关闭未确认。"
                    ) from None

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
