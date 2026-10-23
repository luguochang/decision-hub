"""录制 DSH 逻辑 RPC/事件，不保存登录载体、HTTP 字节或 WebSocket 帧时序。"""

import asyncio
import base64
import binascii
import json
import sqlite3
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, closing

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.cassette_storage import (
    CassetteStore,
    RequestData,
    ResponseData,
    mismatch,
)
from packages.core_v3.research.dsh_protocol import DshConnection, DshStream
from packages.core_v3.research.dsh_wire import decode_object, json_object
from packages.core_v3.research.state_machine import JsonValue

SAFE_REASONS = frozenset(
    {
        "turn_ended_error",
        "stream_ended",
        "invalid_json_object",
        "invalid_json",
        "invalid_stream_frame",
        "invalid_stream_value",
        "authentication_rejected",
        "rpc_http_failure",
        "rpc_identity_mismatch",
        "rpc_rejected",
        "observation_cancelled",
    }
)


def _encoded(value: dict[str, JsonValue]) -> str:
    content = json.dumps(json_object(value), sort_keys=True, ensure_ascii=False, allow_nan=False)
    return base64.b64encode(content.encode("utf-8")).decode("ascii")


def _request(operation: str, data: dict[str, JsonValue]) -> RequestData:
    return RequestData(
        method="DSH", url=f"dsh://logical/{operation}", headers=(), body_b64=_encoded(data)
    )


def _append(
    store: CassetteStore, channel: str, request: RequestData, value: dict[str, JsonValue]
) -> None:
    store.append(
        channel, request, response=ResponseData(status=200, headers=(), body_b64=_encoded(value))
    )


def _error(error: CoreError) -> dict[str, JsonValue]:
    # 上游消息或任意上下文可能携带认证地址；只保留领域码与内部固定原因。
    value: dict[str, JsonValue] = {"error_code": error.code.value}
    reason = error.context.get("reason")
    if isinstance(reason, str) and reason in SAFE_REASONS:
        value["reason"] = reason
    return value


class _RecordingStream:
    def __init__(self, store: CassetteStore, channel: str, stream: DshStream) -> None:
        self.store = store
        self.channel = channel
        self.stream = stream

    async def recv(self) -> dict[str, JsonValue]:
        request = _request("follow/recv", {})
        try:
            value = await self.stream.recv()
        except asyncio.CancelledError:
            _append(
                self.store,
                self.channel,
                request,
                {
                    "error_code": ErrorCode.DSH_SESSION_CANCELLED.value,
                    "reason": "observation_cancelled",
                },
            )
            raise
        except CoreError as error:
            _append(self.store, self.channel, request, _error(error))
            raise
        _append(self.store, self.channel, request, {"value": value})
        return value


class RecordingDshConnection:
    """每个 follow 独立通道，RPC 串行通道；关闭观察由原连接负责。"""

    def __init__(self, store: CassetteStore, cassette_id: str, connection: DshConnection) -> None:
        prefix = f"{cassette_id}:dsh-follow:"
        with closing(sqlite3.connect(store.db_path)) as database:
            exists = database.execute(
                "SELECT 1 FROM cassettes WHERE cassette_id = ? OR substr(cassette_id, 1, ?) = ? "
                "LIMIT 1",
                (f"{cassette_id}:dsh-rpc", len(prefix), prefix),
            ).fetchone()
        if exists is not None:
            raise CoreError(
                ErrorCode.REPLAY_MISMATCH,
                "本次录制必须使用新的 cassette ID。",
                reason="cassette_id_reused",
            )
        self.store = store
        self.cassette_id = cassette_id
        self.connection = connection
        self._rpc_lock = asyncio.Lock()
        self._follow_index = 0

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        recorded = _request("rpc", {"method": method, "request": request, "rpc_id": rpc_id})
        channel = f"{self.cassette_id}:dsh-rpc"
        async with self._rpc_lock:
            try:
                value = await self.connection.rpc(method, request, rpc_id)
            except CoreError as error:
                _append(self.store, channel, recorded, _error(error))
                raise
            _append(self.store, channel, recorded, {"value": value})
            return value

    @asynccontextmanager
    async def follow(self, session_id: str, stream_id: str) -> AsyncGenerator[DshStream]:
        channel = f"{self.cassette_id}:dsh-follow:{self._follow_index}"
        self._follow_index += 1
        request = _request("follow/open", {"session_id": session_id, "stream_id": stream_id})
        manager = self.connection.follow(session_id, stream_id)
        try:
            stream = await manager.__aenter__()
        except CoreError as error:
            _append(self.store, channel, request, _error(error))
            raise
        recorded_open = False
        try:
            _append(self.store, channel, request, {"value": {}})
            recorded_open = True
            yield _RecordingStream(self.store, channel, stream)
        finally:
            close_request = _request("follow/close", {})
            try:
                await manager.__aexit__(*sys.exc_info())
            except CoreError as error:
                if recorded_open:
                    _append(self.store, channel, close_request, _error(error))
                raise
            if recorded_open:
                _append(self.store, channel, close_request, {"value": {}})


class _ReplayChannel:
    def __init__(self, store: CassetteStore, channel: str) -> None:
        self.store = store
        self.channel = channel
        self.sequence = 0

    def read(self, request: RequestData) -> dict[str, JsonValue]:
        exchange = self.store.load(self.channel, self.sequence)
        if request.fingerprint() != exchange.request.fingerprint() or exchange.response is None:
            raise mismatch(self.channel, self.sequence)
        try:
            payload = decode_object(base64.b64decode(exchange.response.body_b64, validate=True))
            if "value" in payload and set(payload) == {"value"}:
                value = json_object(payload["value"])
            else:
                code = payload.get("error_code")
                if not isinstance(code, str) or set(payload) - {"error_code", "reason"}:
                    raise ValueError("invalid recorded failure")
                reason = payload.get("reason")
                if reason is not None and (
                    not isinstance(reason, str) or reason not in SAFE_REASONS
                ):
                    raise ValueError("invalid recorded reason")
                error_code = ErrorCode(code)
                self.sequence += 1
                context = {} if reason is None else {"reason": reason}
                raise CoreError(error_code, "录制中的 DSH 操作失败。", **context)
        except (ValueError, binascii.Error, UnicodeError):
            raise mismatch(self.channel, self.sequence) from None
        self.sequence += 1
        return value


class _ReplayStream:
    def __init__(self, channel: _ReplayChannel) -> None:
        self.channel = channel

    async def recv(self) -> dict[str, JsonValue]:
        return self.channel.read(_request("follow/recv", {}))


class ReplayDshConnection:
    """无 live 连接参数；匹配失败不推进，录制异常推进一次。"""

    def __init__(self, store: CassetteStore, cassette_id: str) -> None:
        self.store = store
        self.cassette_id = cassette_id
        self._rpc_channel = _ReplayChannel(store, f"{cassette_id}:dsh-rpc")
        self._rpc_lock = asyncio.Lock()
        self._follow_index = 0

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        async with self._rpc_lock:
            return self._rpc_channel.read(
                _request("rpc", {"method": method, "request": request, "rpc_id": rpc_id})
            )

    @asynccontextmanager
    async def follow(self, session_id: str, stream_id: str) -> AsyncGenerator[DshStream]:
        channel = _ReplayChannel(self.store, f"{self.cassette_id}:dsh-follow:{self._follow_index}")
        try:
            channel.read(
                _request("follow/open", {"session_id": session_id, "stream_id": stream_id})
            )
        finally:
            if channel.sequence:
                self._follow_index += 1
        try:
            yield _ReplayStream(channel)
        finally:
            channel.read(_request("follow/close", {}))
