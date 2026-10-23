"""阶段处理器只通过带 attempt 归属的上下文更新权威检查点。"""

from dataclasses import dataclass
from typing import Protocol

from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.state_machine import JsonValue, ResearchRun, ResearchStage


class StageContext:
    def __init__(self, executions: ExecutionStore, run: ResearchRun, attempt_id: str) -> None:
        self._executions = executions
        self._run = run
        self._attempt_id = attempt_id

    @property
    def run(self) -> ResearchRun:
        return self._run

    @property
    def attempt_id(self) -> str:
        return self._attempt_id

    def save_checkpoint(self, checkpoint: dict[str, JsonValue]) -> ResearchRun:
        self._run = self._executions.save_checkpoint(self.attempt_id, checkpoint, self.run.version)
        return self._run


@dataclass(frozen=True)
class StageResult:
    checkpoint: dict[str, JsonValue]
    next_stage: ResearchStage | None = None


class StageHandler(Protocol):
    async def execute(self, context: StageContext) -> StageResult: ...

    async def resume(self, context: StageContext) -> StageResult: ...
