"""原生 DSH 边界的 JSON 校验与 WebSocket 载体。"""

import json
import logging
import math
from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Protocol, cast

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.state_machine import JsonValue


class DshSocket(Protocol):
    async def send(self, data: str, /) -> None: ...

    async def recv(self) -> str | bytes: ...

    async def close(self) -> None: ...


type SocketFactory = Callable[[str, dict[str, str]], Awaitable[DshSocket]]

_LOG_REDACTIONS: ContextVar[tuple[tuple[str, str], ...] | None] = ContextVar(
    "dsh_transport_log_redactions", default=None
)
_TRANSPORT_LOGGERS = (
    "httpx",
    "httpcore.connection",
    "httpcore.http11",
    "httpcore.http2",
    "httpcore.proxy",
    "websockets.client",
)


class _CredentialFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        redactions = _LOG_REDACTIONS.get()
        if redactions is not None:
            message = record.getMessage()
            if "set-cookie" in message.lower():
                message = message.partition(" ")[0] + " [authentication headers redacted]"
            for sensitive, replacement in redactions:
                if sensitive:
                    message = message.replace(sensitive, replacement)
            record.msg, record.args = message, ()
        return True


@contextmanager
def redact_transport_logs(redactions: tuple[tuple[str, str], ...]) -> Generator[None]:
    # ContextVar 限定当前异步任务，避免另一个请求的普通日志被静默屏蔽。
    token = _LOG_REDACTIONS.set(redactions)
    log_filter = _CredentialFilter()
    loggers = [logging.getLogger(name) for name in _TRANSPORT_LOGGERS]
    for logger in loggers:
        logger.addFilter(log_filter)
    try:
        yield
    finally:
        for logger in loggers:
            logger.removeFilter(log_filter)
        _LOG_REDACTIONS.reset(token)


async def open_socket(url: str, headers: dict[str, str]) -> DshSocket:
    return await connect(url, additional_headers=headers, proxy=None)


def protocol_error(reason: str) -> CoreError:
    return CoreError(ErrorCode.STAGE_TRANSITION_INVALID, "DSH 协议响应无法确认。", reason=reason)


def _valid_json(value: object) -> bool:
    if value is None or isinstance(value, (str, bool, int)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, list):
        return all(_valid_json(item) for item in cast("list[object]", value))
    if isinstance(value, dict):
        return all(
            isinstance(key, str) and _valid_json(item)
            for key, item in cast("dict[object, object]", value).items()
        )
    return False


def json_object(value: object) -> dict[str, JsonValue]:
    if not isinstance(value, dict) or not _valid_json(cast("object", value)):
        raise protocol_error("invalid_json_object")
    return cast("dict[str, JsonValue]", value)


def decode_object(data: str | bytes) -> dict[str, JsonValue]:
    try:
        return json_object(cast("object", json.loads(data)))
    except (ValueError, UnicodeError, RecursionError):
        raise protocol_error("invalid_json") from None


class NativeDshStream:
    def __init__(self, socket: DshSocket, stream_id: str) -> None:
        self.socket = socket
        self.stream_id = stream_id

    async def recv(self) -> dict[str, JsonValue]:
        while True:
            try:
                frame = decode_object(await self.socket.recv())
            except TimeoutError:
                raise CoreError(ErrorCode.DSH_SESSION_TIMEOUT, "DSH 事件读取超时。") from None
            except (OSError, ConnectionClosed):
                raise CoreError(ErrorCode.DSH_SESSION_CANCELLED, "DSH 事件连接已关闭。") from None
            if frame.get("streamId") != self.stream_id:
                continue
            if frame.get("type") in ("end", "error"):
                raise CoreError(
                    ErrorCode.DSH_SESSION_CANCELLED, "DSH 事件观察已结束。", reason="stream_ended"
                )
            if frame.get("type") != "item":
                raise protocol_error("invalid_stream_frame")
            value = json_object(frame.get("value"))
            if value.get("type") not in ("snapshot", "event"):
                raise protocol_error("invalid_stream_value")
            return value
