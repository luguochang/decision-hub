"""修订开始即把旧成功移入历史，失败或中断不能冒充本轮证据。"""

import asyncio
from datetime import datetime

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.storage import Feature
from packages.core_v3.research.state_machine import ResearchRun, ResearchStage

from .test_evidence import EvidenceEnvironment
from .test_evidence import environment as environment


async def revision(environment: EvidenceEnvironment) -> ResearchRun:
    run = await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    for stage in (ResearchStage.PLAN, ResearchStage.REVIEW, ResearchStage.EVIDENCE):
        run = environment.store.transition("r1", stage, run.checkpoint, run.version)
    return run


@pytest.mark.parametrize("cancel", [False, True])
async def test_failed_or_cancelled_revision_keeps_old_evidence_only_in_history(
    environment: EvidenceEnvironment,
    cancel: bool,
) -> None:
    previous = await revision(environment)
    environment.connection.cancel_prompt = cancel
    environment.connection.fail_prompt = not cancel
    with pytest.raises(asyncio.CancelledError if cancel else CoreError):
        await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    failed = environment.store.get_run("r1")
    assert failed is not None
    assert "evidence" not in failed.checkpoint and "evidence_turn" not in failed.checkpoint
    history = failed.checkpoint["evidence_history"]
    assert isinstance(history, list) and len(history) == 1
    item = history[0]
    assert isinstance(item, dict) and item["evidence"] == previous.checkpoint["evidence"]
    assert item["evidence_execution"] == previous.checkpoint["evidence_execution"]


async def test_crash_after_archive_before_new_intent_resumes_without_duplicate_history(
    environment: EvidenceEnvironment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    previous = await revision(environment)

    class SimulatedCrash(BaseException):
        pass

    def crash(_symbol: str, _as_of: datetime, _types: list[str]) -> list[Feature]:
        raise SimulatedCrash

    monkeypatch.setattr(environment.features, "get_features_as_of", crash)
    with pytest.raises(SimulatedCrash):
        await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    crashed = environment.store.get_run("r1")
    assert crashed is not None and "evidence" not in crashed.checkpoint
    monkeypatch.undo()
    resumed = await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    history = resumed.checkpoint["evidence_history"]
    assert isinstance(history, list) and len(history) == 1
    evidence = resumed.checkpoint["evidence"]
    old = previous.checkpoint["evidence"]
    assert isinstance(evidence, dict) and isinstance(old, dict)
    assert evidence["request_id"] != old["request_id"]


async def test_invalid_history_is_rejected_before_new_side_effect(
    environment: EvidenceEnvironment,
) -> None:
    run = await revision(environment)
    run.checkpoint["evidence_history"] = "invalid"
    environment.store.save_checkpoint("r1", run.checkpoint, run.version)
    before = list(environment.connection.calls)
    with pytest.raises(CoreError):
        await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    assert environment.connection.calls == before
