"""跨中断、日志失败和多槽恢复均依赖真实临时原件，不依赖 Host。"""

from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.cassette_storage import RequestData
from packages.core_v3.research.dsh_outcomes import RecordingDshSession, SessionOutcome
from packages.core_v3.research.model_turn import ModelTurnExecutor
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue, ResearchRun

from .test_model_turn_support import MANIFEST, SimulatedCrash, frames, harness, resumed


async def test_crash_after_user_before_outcome_keeps_real_baseline_on_observe(
    tmp_path: Path,
) -> None:
    value = harness(tmp_path)
    value.backend.history["external"] = frames("old", 0, 0)
    value.backend.crash_after_user = True
    executor = ModelTurnExecutor(
        value.cassettes, value.logs, value.workspace, manager_factory=value.backend.factory
    )
    with pytest.raises(SimulatedCrash):
        await executor.complete(
            value.context,
            slot="macro",
            input_manifest=MANIFEST,
            prompt="合成提示",
            session_id="external",
        )
    value.backend.history["external"].extend(value.backend.pending)
    context = resumed(value, value.context)
    result = await executor.complete(
        context, slot="macro", input_manifest=MANIFEST, prompt="合成提示", session_id="external"
    )
    assert (
        result.result.baseline == 3 and result.result.user_seq == 5 and result.result.end_seq == 7
    )
    assert value.backend.calls == ["session/prompt"]
    assert len(value.backend.follows) == 2


async def test_log_failure_after_raw_success_recovers_offline_without_factory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value = harness(tmp_path)
    original = value.logs.append

    def fail_once(session_id: str, events: tuple[dict[str, JsonValue], ...]) -> int:
        raise CoreError(ErrorCode.REPLAY_MISMATCH, "合成日志写入失败。")

    monkeypatch.setattr(value.logs, "append", fail_once)
    executor = ModelTurnExecutor(
        value.cassettes, value.logs, value.workspace, manager_factory=value.backend.factory
    )
    with pytest.raises(CoreError):
        await executor.complete(
            value.context, slot="macro", input_manifest=MANIFEST, prompt="合成提示"
        )
    monkeypatch.setattr(value.logs, "append", original)
    context = resumed(value, value.context)
    result = await ModelTurnExecutor(value.cassettes, value.logs, value.workspace).complete(
        context, slot="macro", input_manifest=MANIFEST, prompt="合成提示"
    )
    assert len(value.logs.read(result.result.session_id)) == 4
    assert value.backend.factories == 1


async def test_failed_snapshot_checkpoint_blocks_prompt_before_any_paid_call(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value = harness(tmp_path)
    save = StageContext.save_checkpoint

    def guarded(context: StageContext, checkpoint: dict[str, JsonValue]) -> ResearchRun:
        groups = checkpoint.get("model_turns")
        if isinstance(groups, dict):
            slot = groups.get("macro")
            if isinstance(slot, dict) and slot.get("observed_baseline") is not None:
                raise CoreError(ErrorCode.REPLAY_MISMATCH, "合成 snapshot 保存失败。")
        return save(context, checkpoint)

    monkeypatch.setattr(StageContext, "save_checkpoint", guarded)
    with pytest.raises(CoreError):
        await ModelTurnExecutor(
            value.cassettes, value.logs, value.workspace, manager_factory=value.backend.factory
        ).complete(value.context, slot="macro", input_manifest=MANIFEST, prompt="合成提示")
    assert "session/prompt" not in value.backend.calls


async def test_three_slots_resume_replay_observe_then_start_remaining_slot(tmp_path: Path) -> None:
    value = harness(tmp_path)
    executor = ModelTurnExecutor(
        value.cassettes, value.logs, value.workspace, manager_factory=value.backend.factory
    )
    first = await executor.complete(
        value.context, slot="macro", input_manifest=MANIFEST, prompt="宏观"
    )
    value.backend.prompt_lost = True
    with pytest.raises(CoreError):
        await executor.complete(
            value.context, slot="funding", input_manifest=MANIFEST, prompt="资金"
        )
    value.backend.prompt_lost = False
    context = resumed(value, value.context)
    replayed = await executor.complete(
        context, slot="macro", input_manifest=MANIFEST, prompt="宏观"
    )
    observed = await executor.complete(
        context, slot="funding", input_manifest=MANIFEST, prompt="资金"
    )
    final = await executor.complete(context, slot="price", input_manifest=MANIFEST, prompt="价格")
    assert replayed.result == first.result
    assert len({first.result.session_id, observed.result.session_id, final.result.session_id}) == 3
    assert value.backend.calls.count("session/prompt") == 3 and value.backend.factories == 4
    context = resumed(value, context)
    offline = ModelTurnExecutor(value.cassettes, value.logs, value.workspace)
    for slot, prompt in (("macro", "宏观"), ("funding", "资金"), ("price", "价格")):
        await offline.complete(context, slot=slot, input_manifest=MANIFEST, prompt=prompt)
    assert value.backend.factories == 4


async def test_failed_replay_segment_finds_original_success_on_third_attempt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value = harness(tmp_path)
    value.backend.history["external"] = frames("old", 0, 0)
    executor = ModelTurnExecutor(
        value.cassettes, value.logs, value.workspace, manager_factory=value.backend.factory
    )
    first = await executor.complete(
        value.context,
        slot="macro",
        input_manifest=MANIFEST,
        prompt="合成提示",
        session_id="external",
    )
    context = resumed(value, value.context)

    def fail_copy(self: RecordingDshSession, request: RequestData, outcome: SessionOutcome) -> None:
        raise CoreError(ErrorCode.REPLAY_MISMATCH, "合成重播结果落盘失败。")

    offline = ModelTurnExecutor(value.cassettes, value.logs, value.workspace)
    with monkeypatch.context() as recording_patch:
        recording_patch.setattr(RecordingDshSession, "_append", fail_copy)
        with pytest.raises(CoreError):
            await offline.complete(
                context,
                slot="macro",
                input_manifest=MANIFEST,
                prompt="合成提示",
                session_id="external",
            )
    context = resumed(value, context)
    final = await offline.complete(
        context, slot="macro", input_manifest=MANIFEST, prompt="合成提示", session_id="external"
    )
    assert final.result == first.result and final.result.baseline == 3
    assert value.backend.factories == 1 and value.backend.calls == ["session/prompt"]


async def test_intent_written_before_failed_checkpoint_is_safe_unarmed_orphan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value = harness(tmp_path)
    original = StageContext.save_checkpoint

    def failed_save(context: StageContext, checkpoint: dict[str, JsonValue]) -> ResearchRun:
        raise CoreError(ErrorCode.STAGE_TRANSITION_INVALID, "合成 CAS 失败。")

    monkeypatch.setattr(StageContext, "save_checkpoint", failed_save)
    executor = ModelTurnExecutor(
        value.cassettes, value.logs, value.workspace, manager_factory=value.backend.factory
    )
    with pytest.raises(CoreError):
        await executor.complete(
            value.context, slot="macro", input_manifest=MANIFEST, prompt="合成提示"
        )
    assert not value.backend.calls and value.backend.factories == 0
    monkeypatch.setattr(StageContext, "save_checkpoint", original)
    context = resumed(value, value.context)
    await executor.complete(context, slot="macro", input_manifest=MANIFEST, prompt="合成提示")
    assert value.backend.factories == 1 and value.backend.calls.count("session/prompt") == 1


@pytest.mark.parametrize("configuration", ["missing", "local_failure"])
async def test_local_factory_failure_can_start_after_configuration_is_fixed(
    tmp_path: Path,
    configuration: str,
) -> None:
    value = harness(tmp_path)

    async def broken_factory():
        raise RuntimeError("合成连接配置错误；没有外部调用。")

    executor = ModelTurnExecutor(
        value.cassettes,
        value.logs,
        value.workspace,
        manager_factory=broken_factory if configuration == "local_failure" else None,
    )
    with pytest.raises((CoreError, RuntimeError)):
        await executor.complete(
            value.context, slot="macro", input_manifest=MANIFEST, prompt="合成提示"
        )
    assert not value.backend.calls
    context = resumed(value, value.context)
    fixed = ModelTurnExecutor(
        value.cassettes, value.logs, value.workspace, manager_factory=value.backend.factory
    )
    result = await fixed.complete(context, slot="macro", input_manifest=MANIFEST, prompt="合成提示")
    assert result.result.output == {"unvalidated_business": True}
    assert value.backend.calls.count("session/create") == 1
    assert value.backend.calls.count("session/prompt") == 1
