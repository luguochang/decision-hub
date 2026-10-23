"""异步轻采集的绝对HTTP期限与原件录制；沿用既有cassette格式。"""

import asyncio
import base64

import httpx

from packages.core_v3.research.cassette import CONTENT_HEADERS, CassetteStore
from packages.core_v3.research.cassette_storage import RequestData, ResponseData, TransportFailure


async def _request(request: httpx.Request) -> RequestData:
    return RequestData(
        method=request.method,
        url=str(request.url),
        headers=tuple(
            sorted(
                (name, value)
                for name, value in request.headers.multi_items()
                if name in CONTENT_HEADERS
            )
        ),
        body_b64=base64.b64encode(await request.aread()).decode("ascii"),
    )


async def _response(response: httpx.Response) -> ResponseData:
    headers = tuple(response.headers.multi_items())
    if response.is_stream_consumed:
        raw = response.content
        if "content-encoding" in response.headers:
            headers = tuple(
                (name, value)
                for name, value in headers
                if name not in ("content-encoding", "content-length")
            )
    else:
        raw = b"".join([part async for part in response.aiter_raw()])
    return ResponseData(
        status=response.status_code, headers=headers, body_b64=base64.b64encode(raw).decode("ascii")
    )


class MinuteTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        store: CassetteStore,
        cassette_id: str,
        transport: httpx.AsyncBaseTransport,
        timeout_seconds: float,
    ) -> None:
        self.store, self.cassette_id, self.transport = store, cassette_id, transport
        self.timeout_seconds = timeout_seconds

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        requested = await _request(request)
        try:
            async with asyncio.timeout(self.timeout_seconds):
                response = await self.transport.handle_async_request(request)
                try:
                    recorded = await _response(response)
                finally:
                    await response.aclose()
        except (TimeoutError, httpx.TransportError) as error:
            failure = (
                httpx.ReadTimeout("monitor_request_deadline_exceeded", request=request)
                if isinstance(error, TimeoutError)
                else error
            )
            self.store.append(
                self.cassette_id,
                requested,
                error=TransportFailure(type=type(failure).__name__, message=type(failure).__name__),
            )
            raise failure from error
        self.store.append(self.cassette_id, requested, response=recorded)
        return httpx.Response(
            recorded.status,
            headers=recorded.headers,
            content=base64.b64decode(recorded.body_b64),
            request=request,
        )

    async def aclose(self) -> None:
        await self.transport.aclose()
