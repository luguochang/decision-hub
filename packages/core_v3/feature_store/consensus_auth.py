"""放在 RecordingTransport 内侧，防止认证信息经异常、日志或回显进入原件。"""

import json
import logging
from collections.abc import Generator
from contextlib import contextmanager
from typing import cast

import httpx


class _SecretFilter(logging.Filter):
    def __init__(self, secret: str) -> None:
        super().__init__()
        self.secret = secret

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if self.secret in message:
            record.msg, record.args = message.replace(self.secret, "[REDACTED]"), ()
        if record.exc_info and self.secret in str(record.exc_info[1]):
            record.exc_info, record.exc_text = None, None
        if record.exc_text and self.secret in record.exc_text:
            record.exc_text = record.exc_text.replace(self.secret, "[REDACTED]")
        return True


@contextmanager
def _protected_logging(secret: str) -> Generator[None]:
    if not secret:
        yield
        return
    names = tuple(logging.Logger.manager.loggerDict)
    loggers = [logging.getLogger(), *(logging.getLogger(name) for name in names)]
    targets: dict[int, logging.Logger | logging.Handler] = {}
    for logger in loggers:
        targets[id(logger)] = logger
        for handler in logger.handlers:
            targets[id(handler)] = handler
    if logging.lastResort is not None:
        targets[id(logging.lastResort)] = logging.lastResort
    guard = _SecretFilter(secret)
    for target in targets.values():
        target.addFilter(guard)
    try:
        yield
    finally:
        for target in targets.values():
            target.removeFilter(guard)


def _public_request(request: httpx.Request) -> httpx.Request:
    headers = [
        (name, value) for name, value in request.headers.raw if name.lower() != b"authorization"
    ]
    return httpx.Request(request.method, request.url, headers=headers, content=request.read())


def _decoded_copy(body: bytes, headers: list[tuple[bytes, bytes]]) -> bytes:
    copy = httpx.Response(200, headers=headers, stream=httpx.ByteStream(body))
    try:
        return copy.read()
    finally:
        copy.close()


def _pairs(values: list[tuple[str, object]]) -> list[tuple[str, object]]:
    return values


def _echoes_secret(body: bytes, secret: str) -> bool:
    if secret.encode() in body:
        return True
    try:
        payload: object = json.loads(body, object_pairs_hook=_pairs)
    except (ValueError, UnicodeError):
        return False
    pending: list[object] = [payload]
    while pending:
        value = pending.pop()
        if isinstance(value, str) and secret in value:
            return True
        if isinstance(value, (list, tuple)):
            pending.extend(cast(list[object] | tuple[object, ...], value))
    return False


def _buffer_response(
    response: httpx.Response, request: httpx.Request, secret: str
) -> httpx.Response:
    try:
        headers = response.headers.raw
        encodings = response.headers.get("Content-Encoding", "identity")
        if any(
            part.strip().lower() not in {"identity", "gzip", "deflate"}
            for part in encodings.split(",")
        ):
            raise httpx.RemoteProtocolError("提供方使用了未支持的压缩编码。", request=request)
        if response.is_stream_consumed:
            body = response.content
            if "content-encoding" in response.headers:
                headers = [
                    (name, value)
                    for name, value in headers
                    if name.lower() not in {b"content-encoding", b"content-length"}
                ]
        else:
            body = b"".join(response.iter_raw())
        if secret and (
            _echoes_secret(body, secret)
            or _echoes_secret(_decoded_copy(body, headers), secret)
            or any(secret.encode() in value for _, value in headers)
        ):
            raise httpx.RemoteProtocolError("提供方响应包含认证信息，禁止归档。", request=request)
        return httpx.Response(
            response.status_code, headers=headers, stream=httpx.ByteStream(body), request=request
        )
    finally:
        response.close()


class ConsensusSafeTransport(httpx.BaseTransport):
    """仅包装实际网络底层；离线 ReplayTransport 无需凭据或此包装器。"""

    def __init__(self, transport: httpx.BaseTransport) -> None:
        self.transport = transport

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        public = _public_request(request)
        secret = request.headers.get("Authorization", "")
        with _protected_logging(secret):
            try:
                response = self.transport.handle_request(request)
                return _buffer_response(response, public, secret)
            except httpx.TransportError as error:
                raise type(error)("经济共识 HTTP 传输失败。", request=public) from None
            except Exception:
                raise httpx.TransportError("经济共识 HTTP 底层执行失败。", request=public) from None

    def close(self) -> None:
        self.transport.close()
