"""先持久化首次实际 snapshot 基线，再允许 DSHSessionManager 发送 prompt。"""

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager

from packages.core_v3.research.dsh_events import integer, object_value
from packages.core_v3.research.dsh_protocol import DshConnection, DshStream
from packages.core_v3.research.model_turn_models import invalid
from packages.core_v3.research.state_machine import JsonValue


class _Stream:
    def __init__(self, stream: DshStream, session_id: str, save: Callable[[int], None]) -> None:
        self.stream, self.session_id, self.save = stream, session_id, save
        self.first = True

    async def recv(self) -> dict[str, JsonValue]:
        frame = await self.stream.recv()
        if self.first:
            self.first = False
            if (
                frame.get("type") != "snapshot"
                or object_value(frame.get("header")).get("id") != self.session_id
            ):
                raise invalid("model_turn_snapshot_identity_mismatch")
            self.save(integer(frame.get("cursor"), minimum=-1))
        return frame


class SnapshotConnection:
    def __init__(self, connection: DshConnection, save: Callable[[int], None]) -> None:
        self.connection, self.save = connection, save

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        return await self.connection.rpc(method, request, rpc_id)

    @asynccontextmanager
    async def follow(self, session_id: str, stream_id: str) -> AsyncGenerator[DshStream]:
        async with self.connection.follow(session_id, stream_id) as stream:
            yield _Stream(stream, session_id, self.save)
