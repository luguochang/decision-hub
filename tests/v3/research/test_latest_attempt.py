"""最新阶段归属来自执行原件，不能由可变检查点声称自己是当前轮。"""

from datetime import datetime

from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.state_machine import ResearchStage, ResearchStore


def test_latest_attempt_is_optional_and_scoped_to_run_and_stage(
    research_store: ResearchStore, as_of: datetime
) -> None:
    executions = ExecutionStore(research_store)
    assert executions.latest_attempt("missing", ResearchStage.EVIDENCE) is None
    run = research_store.create_run("first", "BTC-USDT-PERP", "4h", as_of)
    run = research_store.transition(run.run_id, ResearchStage.PREPARE, {}, run.version)
    first = executions.begin(run)
    assert executions.latest_attempt(run.run_id, ResearchStage.PREPARE) == first
    assert executions.latest_attempt(run.run_id, ResearchStage.EVIDENCE) is None
    other = research_store.create_run("second", "ETH-USDT-PERP", "4h", as_of)
    other = research_store.transition(other.run_id, ResearchStage.PREPARE, {}, other.version)
    second = executions.begin(other)
    assert executions.latest_attempt(other.run_id, ResearchStage.PREPARE) == second
    assert executions.latest_attempt(run.run_id, ResearchStage.PREPARE) == first
    assert research_store.get_run(run.run_id) == run


def test_latest_attempt_includes_superseding_and_new_evidence_rounds(
    research_store: ResearchStore, as_of: datetime
) -> None:
    executions = ExecutionStore(research_store)
    run = research_store.create_run("rounds", "BTC-USDT-PERP", "4h", as_of)
    run = research_store.transition(run.run_id, ResearchStage.PREPARE, {}, run.version)
    first = executions.begin(run)
    second = executions.begin(run)
    assert executions.latest_attempt(run.run_id, ResearchStage.PREPARE) == second
    assert executions.get_attempt(first.attempt_id).status == "superseded"
    run = executions.complete(second.attempt_id, ResearchStage.EVIDENCE, {}, run.version)
    evidence = executions.begin(run)
    for target in (
        ResearchStage.FORECAST,
        ResearchStage.PLAN,
        ResearchStage.REVIEW,
        ResearchStage.EVIDENCE,
    ):
        assert run.stage is not None
        attempt = executions.latest_attempt(run.run_id, run.stage)
        assert attempt is not None
        run = executions.complete(attempt.attempt_id, target, {}, run.version)
        if target is not ResearchStage.EVIDENCE:
            executions.begin(run)
    current = executions.begin(run)
    assert current.mode == "execute" and current.previous_attempt_id is None
    assert executions.latest_attempt(run.run_id, ResearchStage.EVIDENCE) == current
    assert executions.get_attempt(evidence.attempt_id).status == "completed"
