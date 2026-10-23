"""阶段上下文只允许读取同研究、同阶段的持久化执行归属。"""

from datetime import datetime

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import ResearchStage, ResearchStore


def test_context_reads_same_run_stage_attempt_but_rejects_foreign_identity(
    research_store: ResearchStore,
    as_of: datetime,
) -> None:
    executions = ExecutionStore(research_store)
    contexts: list[StageContext] = []
    for run_id in ("r1", "r2"):
        run = research_store.create_run(run_id, "BTC-USDT-PERP", "4h", as_of)
        run = research_store.transition(run_id, ResearchStage.PREPARE, {}, run.version)
        attempt = executions.begin(run)
        contexts.append(StageContext(executions, run, attempt.attempt_id))
    first, second = contexts
    assert first.get_attempt(first.attempt_id).run_id == "r1"
    with pytest.raises(CoreError):
        first.get_attempt(second.attempt_id)
    advanced = executions.complete(first.attempt_id, ResearchStage.EVIDENCE, {}, first.run.version)
    evidence = executions.begin(advanced)
    context = StageContext(executions, advanced, evidence.attempt_id)
    with pytest.raises(CoreError):
        context.get_attempt(first.attempt_id)
    assert context.get_attempt(evidence.attempt_id).stage is ResearchStage.EVIDENCE
