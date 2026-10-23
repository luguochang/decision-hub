"""注入合成 Native 边界，验证惰性认证与只关闭自有连接。"""

from pathlib import Path

import pytest

from apps.worker_v3 import runtime
from apps.worker_v3.runtime_config import RuntimeConfig
from packages.core_v3.research.stage_evidence import EvidenceStage
from packages.core_v3.research.state_machine import ResearchStage

from .test_market_runtime_support import RuntimeBackend


class OwnedNative(RuntimeBackend):
    def __init__(self) -> None:
        super().__init__()
        self.authenticated = 0
        self.closed = 0

    async def authenticate(self, launch_url: str) -> None:
        assert launch_url == "http://localhost:4848/?token=synthetic-secret"
        self.authenticated += 1

    async def aclose(self) -> None:
        self.closed += 1


async def test_unused_native_is_not_created_or_authenticated(
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(origin: str) -> OwnedNative:
        raise AssertionError("纯恢复/尚未运行不得启动认证")

    monkeypatch.setattr(runtime, "NativeDshConnection", forbidden)
    async with runtime.open_runtime(
        RuntimeConfig(db_path, launch_url="http://localhost:4848/?token=synthetic-secret")
    ):
        pass


async def test_owned_native_authenticated_once_then_closed_on_error(
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = OwnedNative()
    origins: list[str] = []

    def native(origin: str) -> OwnedNative:
        origins.append(origin)
        return backend

    monkeypatch.setattr(runtime, "NativeDshConnection", native)
    config = RuntimeConfig(db_path, launch_url="http://localhost:4848/?token=synthetic-secret")
    with pytest.raises(RuntimeError, match="synthetic-runtime-exit"):
        async with runtime.open_runtime(config) as scheduler:
            assert scheduler.runner is not None
            evidence = scheduler.runner.handlers[ResearchStage.EVIDENCE]
            assert isinstance(evidence, EvidenceStage)
            await evidence.manager.create_workspace(str(db_path.parent))
            await evidence.manager.create_workspace(str(db_path.parent))
            raise RuntimeError("synthetic-runtime-exit")
    assert origins == ["http://localhost:4848"]
    assert backend.authenticated == backend.closed == 1


async def test_injected_external_connection_remains_owned_by_caller(db_path: Path) -> None:
    backend = OwnedNative()
    config = RuntimeConfig(db_path, launch_url="http://localhost:4848/?token=synthetic-secret")
    async with runtime.open_runtime(config, connection=backend):
        pass
    assert backend.authenticated == backend.closed == 0
