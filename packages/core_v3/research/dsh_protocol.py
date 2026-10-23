"""原生 DSH 的逻辑 RPC 与 follow 边界，供实际连接和离线录制共用。"""

from contextlib import AbstractAsyncContextManager
from typing import Protocol

from packages.core_v3.research.state_machine import JsonValue


class DshStream(Protocol):
    async def recv(self) -> dict[str, JsonValue]: ...


class DshConnection(Protocol):
    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]: ...

    def follow(self, session_id: str, stream_id: str) -> AbstractAsyncContextManager[DshStream]: ...
