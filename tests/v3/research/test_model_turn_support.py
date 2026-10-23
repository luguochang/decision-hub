"""合成原生 DSH 与真实临时存储，仅供模型轮次壳的离线测试。"""

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.dsh_protocol import DshStream
from packages.core_v3.research.dsh_session import DshSessionManager
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchStore

AS_OF = datetime(2026, 10, 24, tzinfo=UTC)
MANIFEST: dict[str, JsonValue] = {"frozen_sha256": "a" * 64, "value": "100.00000001"}


class SimulatedCrash(BaseException):
    pass


def frames(request: str, start: int, turn: int) -> list[dict[str, JsonValue]]:
    events: list[tuple[str, dict[str, JsonValue]]] = [
        ("turn/start", {"turn": turn}),
        ("user/message", {"source": {"kind": "user", "rpcId": request}}),
        (
            "assistant/message",
            {
                "turn": turn,
                "step": 0,
                "message": {"content": [{"type": "text", "text": '{"unvalidated_business":true}'}]},
            },
        ),
        ("turn/end", {"turn": turn, "reason": {"kind": "completed"}}),
    ]
    return [
        {"type": "event", "event": {"seq": start + i, "type": kind, "data": data}}
        for i, (kind, data) in enumerate(events)
    ]


class Stream:
    def __init__(self, backend: "Backend", session_id: str) -> None:
        self.backend, self.session_id = backend, session_id
        self.opened = False
        self.position = len(backend.history.get(session_id, []))

    async def recv(self) -> dict[str, JsonValue]:
        history = self.backend.history.setdefault(self.session_id, [])
        if not self.opened:
            self.opened = True
            return {
                "type": "snapshot",
                "header": {"id": self.session_id},
                "cursor": len(history) - 1,
                "records": list(history),
                "hasMore": False,
            }
        if self.position < len(history):
            frame = history[self.position]
            self.position += 1
            return frame
        raise CoreError(ErrorCode.STAGE_TRANSITION_INVALID, "合成断流。", reason="stream_ended")


class Backend:
    def __init__(self) -> None:
        self.history: dict[str, list[dict[str, JsonValue]]] = {}
        self.calls: list[str] = []
        self.follows: list[str] = []
        self.create_lost = False
        self.prompt_lost = False
        self.crash_after_user = False
        self.on_prompt: Callable[[], None] | None = None
        self.factories = 0

    async def factory(self) -> DshSessionManager:
        self.factories += 1
        return DshSessionManager(self)

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        self.calls.append(method)
        if method == "workspace/create":
            return {"workspace": {"workspaceId": "synthetic-workspace"}}
        session_id = request.get("sessionId")
        assert isinstance(session_id, str)
        history = self.history.setdefault(session_id, [])
        if method == "session/create":
            if self.create_lost:
                raise CoreError(ErrorCode.DSH_SESSION_TIMEOUT, "合成创建 ACK 丢失。")
            return {"sessionId": session_id}
        assert method == "session/prompt"
        if self.on_prompt is not None:
            self.on_prompt()
        generated = frames(rpc_id, len(history), len(history) // 4)
        history.extend(generated[:2] if self.crash_after_user else generated)
        if self.crash_after_user:
            self.pending = generated[2:]
            raise SimulatedCrash
        if self.prompt_lost:
            raise CoreError(ErrorCode.DSH_SESSION_TIMEOUT, "合成 prompt ACK 丢失。")
        return {"accepted": True}

    @asynccontextmanager
    async def follow(self, session_id: str, stream_id: str) -> AsyncGenerator[DshStream]:
        self.follows.append(session_id)
        yield Stream(self, session_id)


@dataclass
class Harness:
    runs: ResearchStore
    executions: ExecutionStore
    cassettes: CassetteStore
    logs: SessionLogStore
    backend: Backend
    workspace: Path
    context: StageContext


def harness(tmp_path: Path, run_id: str = "synthetic-run") -> Harness:
    db = tmp_path / "research.sqlite3"
    runs = ResearchStore(db)
    run = runs.create_run(run_id, "BTC-USDT-PERP", "4h", AS_OF)
    for stage in (ResearchStage.PREPARE, ResearchStage.EVIDENCE, ResearchStage.FORECAST):
        run = runs.transition(run_id, stage, run.checkpoint, run.version)
    executions = ExecutionStore(runs)
    attempt = executions.begin(run)
    return Harness(
        runs,
        executions,
        CassetteStore(db, tmp_path / "cassettes"),
        SessionLogStore(db),
        Backend(),
        tmp_path / "workspace",
        StageContext(executions, run, attempt.attempt_id),
    )


def resumed(value: Harness, context: StageContext) -> StageContext:
    error = CoreError(ErrorCode.STAGE_TRANSITION_INVALID, "合成业务失败。")
    failed = value.executions.terminate(context.attempt_id, error, context.run.version)
    run = value.runs.resume_failed(failed.run_id, failed.version)
    attempt = value.executions.begin(run)
    return StageContext(value.executions, run, attempt.attempt_id)


def new_round(value: Harness, context: StageContext) -> StageContext:
    run = value.executions.complete(
        context.attempt_id, ResearchStage.PLAN, context.run.checkpoint, context.run.version
    )
    for stage in (ResearchStage.REVIEW, ResearchStage.EVIDENCE, ResearchStage.FORECAST):
        run = value.runs.transition(run.run_id, stage, run.checkpoint, run.version)
    attempt = value.executions.begin(run)
    return StageContext(value.executions, run, attempt.attempt_id)
