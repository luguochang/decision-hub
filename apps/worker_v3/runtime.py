"""显式配置才启用新链路，退出仅关闭本运行时拥有的资源。"""

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from apps.api_v3.config import database_path
from apps.worker_v3.public_inputs import PacedPublicTransport
from apps.worker_v3.research_runtime import configured_scheduler
from apps.worker_v3.research_scheduler import ResearchScheduler
from apps.worker_v3.runtime_config import RuntimeConfig, load_paper_policy, registry_proxy
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.dsh_protocol import DshConnection, DshStream
from packages.core_v3.research.dsh_session import DshSessionManager
from packages.core_v3.research.dsh_transport import NativeDshConnection
from packages.core_v3.research.request_queue import RequestStore
from packages.core_v3.research.state_machine import JsonValue, ResearchStore


def create_scheduler(db_path: Path | None = None) -> ResearchScheduler:
    path = db_path or database_path()
    return ResearchScheduler(RequestStore(path), ResearchStore(path))


class LazyNativeConnection:
    def __init__(self, config: RuntimeConfig) -> None:
        self._config = config
        self._native: NativeDshConnection | None = None
        self._authenticated = False

    async def _ready(self) -> NativeDshConnection:
        launch_url = self._config.launch_url
        if launch_url is None:
            raise ValueError("缺少显式 DSH 启动配置。")
        if self._native is None:
            parsed = urlsplit(launch_url)
            self._native = NativeDshConnection(f"{parsed.scheme}://{parsed.netloc}")
        if not self._authenticated:
            await self._native.authenticate(launch_url)
            self._authenticated = True
        return self._native

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        return await (await self._ready()).rpc(method, request, rpc_id)

    @asynccontextmanager
    async def follow(self, session_id: str, stream_id: str) -> AsyncGenerator[DshStream]:
        async with (await self._ready()).follow(session_id, stream_id) as stream:
            yield stream

    async def aclose(self) -> None:
        if self._native is not None:
            await self._native.aclose()


@asynccontextmanager
async def open_runtime(
    config: RuntimeConfig | None = None,
    *,
    transport_factory: Callable[[], httpx.BaseTransport] | None = None,
    connection: DshConnection | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> AsyncGenerator[ResearchScheduler]:
    config = RuntimeConfig.from_environment() if config is None else config
    if config.launch_url is None:
        yield create_scheduler(config.db_path)
        return
    owned = LazyNativeConnection(config) if connection is None else None
    manager = DshSessionManager(connection if connection is not None else owned_connection(owned))

    def public_transport() -> httpx.BaseTransport:
        return PacedPublicTransport(
            httpx.HTTPTransport(proxy=registry_proxy(), retries=0, trust_env=False)
        )

    try:
        with FeatureStore(config.db_path) as features:
            policy = load_paper_policy(config.policy_path, clock)
            yield configured_scheduler(
                config, features, manager, policy, transport_factory or public_transport, clock
            )
    finally:
        if owned is not None:
            await owned.aclose()


def owned_connection(value: LazyNativeConnection | None) -> LazyNativeConnection:
    assert value is not None
    return value
