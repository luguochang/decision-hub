"""通用 HTTPX 同步录制与严格离线回放；不依赖上层行情或 DSH 业务。"""

import base64
import binascii

import httpx

from packages.core_v3.research.cassette_storage import CassetteStore as CassetteStore
from packages.core_v3.research.cassette_storage import (
    RequestData,
    ResponseData,
    TransportFailure,
    mismatch,
)

CONTENT_HEADERS = frozenset(
    {
        "content-type",
        "content-encoding",
        "accept",
        "accept-encoding",
        "range",
        "if-match",
        "if-none-match",
    }
)
TRANSPORT_ERRORS = {
    error.__name__: error
    for error in (
        httpx.TransportError,
        httpx.TimeoutException,
        httpx.ConnectTimeout,
        httpx.ReadTimeout,
        httpx.WriteTimeout,
        httpx.PoolTimeout,
        httpx.NetworkError,
        httpx.ConnectError,
        httpx.ReadError,
        httpx.WriteError,
        httpx.CloseError,
        httpx.ProtocolError,
        httpx.LocalProtocolError,
        httpx.RemoteProtocolError,
        httpx.ProxyError,
        httpx.UnsupportedProtocol,
    )
}


def _request_data(request: httpx.Request) -> RequestData:
    return RequestData(
        method=request.method,
        url=str(request.url.copy_with(userinfo=b"")),
        headers=tuple(
            sorted(
                (
                    (name.decode("ascii").lower(), value.decode("latin-1"))
                    for name, value in request.headers.raw
                    if name.decode("ascii").lower() in CONTENT_HEADERS
                ),
                key=lambda header: header[0],
            )
        ),
        body_b64=base64.b64encode(request.read()).decode("ascii"),
    )


def _response_data(response: httpx.Response) -> ResponseData:
    headers = response.headers.raw
    if response.is_stream_consumed:
        # MockTransport 和预读包装器已解压，无法再把原 Content-Encoding 绑定到解压后的内容。
        body = response.content
        if "content-encoding" in response.headers:
            headers = [
                (name, value)
                for name, value in headers
                if name.lower() not in {b"content-encoding", b"content-length"}
            ]
    else:
        body = b"".join(response.iter_raw())
    return ResponseData(
        status=response.status_code,
        headers=tuple((name.decode("latin-1"), value.decode("latin-1")) for name, value in headers),
        body_b64=base64.b64encode(body).decode("ascii"),
    )


def _response(data: ResponseData, request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        data.status,
        headers=[(name.encode("latin-1"), value.encode("latin-1")) for name, value in data.headers],
        stream=httpx.ByteStream(base64.b64decode(data.body_b64, validate=True)),
        request=request,
    )


class RecordingTransport(httpx.BaseTransport):
    def __init__(
        self, store: CassetteStore, cassette_id: str, transport: httpx.BaseTransport
    ) -> None:
        self.store = store
        self.cassette_id = cassette_id
        self.transport = transport

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        recorded_request = _request_data(request)
        response: httpx.Response | None = None
        try:
            response = self.transport.handle_request(request)
            data = _response_data(response)
        except httpx.TransportError as error:
            self.store.append(
                self.cassette_id,
                recorded_request,
                error=TransportFailure(type=type(error).__name__, message=str(error)),
            )
            raise
        finally:
            if response is not None:
                response.close()
        self.store.append(self.cassette_id, recorded_request, response=data)
        return _response(data, request)

    def close(self) -> None:
        self.transport.close()


class ReplayTransport(httpx.BaseTransport):
    """每个实例从序号 0 开始；匹配失败不推进，已回放异常计作一次已消费交互。"""

    def __init__(self, store: CassetteStore, cassette_id: str) -> None:
        self.store = store
        self.cassette_id = cassette_id
        self.sequence = 0

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        exchange = self.store.load(self.cassette_id, self.sequence)
        if _request_data(request).fingerprint() != exchange.request.fingerprint():
            raise mismatch(self.cassette_id, self.sequence)
        if exchange.error is not None:
            error_type = TRANSPORT_ERRORS.get(exchange.error.type)
            if error_type is None:
                raise mismatch(self.cassette_id, self.sequence)
            self.sequence += 1
            raise error_type(exchange.error.message, request=request)
        if exchange.response is None:
            raise mismatch(self.cassette_id, self.sequence)
        try:
            response = _response(exchange.response, request)
        except (ValueError, binascii.Error, UnicodeError) as error:
            raise mismatch(self.cassette_id, self.sequence) from error
        self.sequence += 1
        return response
