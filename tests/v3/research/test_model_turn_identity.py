"""修改检查点索引不能改变已经内容寻址保存的模型执行身份。"""

from copy import deepcopy
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.research.model_turn import ModelTurnExecutor
from packages.core_v3.research.model_turn_models import input_hash
from packages.core_v3.research.state_machine import JsonValue

from .test_model_turn_support import MANIFEST, harness, new_round, resumed


@pytest.mark.parametrize(
    "field,value",
    [
        ("run_id", "foreign"),
        ("slot", "foreign"),
        ("stage", "plan"),
        ("attempt_id", "foreign"),
        ("preset", "foreign"),
        ("workspace_path", "foreign"),
        ("parent_cassette_id", "foreign"),
        ("observed_baseline", 0),
    ],
)
async def test_current_and_segment_tampering_rejected_before_live_factory(
    tmp_path: Path,
    field: str,
    value: JsonValue,
) -> None:
    state = harness(tmp_path)
    executor = ModelTurnExecutor(
        state.cassettes, state.logs, state.workspace, manager_factory=state.backend.factory
    )
    await executor.complete(state.context, slot="macro", input_manifest=MANIFEST, prompt="合成提示")
    checkpoint = deepcopy(state.context.run.checkpoint)
    turns, segments = checkpoint["model_turns"], checkpoint["model_turn_segments"]
    assert isinstance(turns, dict) and isinstance(turns["macro"], dict)
    assert isinstance(segments, dict) and isinstance(segments["macro"], list)
    turns["macro"][field] = value
    segments["macro"][-1] = deepcopy(turns["macro"])
    state.context.save_checkpoint(checkpoint)
    context = resumed(state, state.context)
    with pytest.raises(CoreError):
        await executor.complete(context, slot="macro", input_manifest=MANIFEST, prompt="合成提示")
    assert state.backend.factories == 1


@pytest.mark.parametrize("change", ["manifest", "prompt", "session"])
async def test_resume_input_or_prompt_changes_are_rejected(tmp_path: Path, change: str) -> None:
    state = harness(tmp_path)
    executor = ModelTurnExecutor(
        state.cassettes, state.logs, state.workspace, manager_factory=state.backend.factory
    )
    await executor.complete(state.context, slot="macro", input_manifest=MANIFEST, prompt="合成提示")
    context = resumed(state, state.context)
    with pytest.raises(CoreError):
        await executor.complete(
            context,
            slot="macro",
            input_manifest={"changed": True} if change == "manifest" else MANIFEST,
            prompt="改变" if change == "prompt" else "合成提示",
            session_id="foreign" if change == "session" else None,
        )
    assert state.backend.factories == 1


async def test_forged_manifest_and_its_matching_hash_still_fail_original_binding(
    tmp_path: Path,
) -> None:
    state = harness(tmp_path)
    executor = ModelTurnExecutor(
        state.cassettes, state.logs, state.workspace, manager_factory=state.backend.factory
    )
    await executor.complete(state.context, slot="macro", input_manifest=MANIFEST, prompt="合成提示")
    checkpoint = deepcopy(state.context.run.checkpoint)
    turns, segments = checkpoint["model_turns"], checkpoint["model_turn_segments"]
    assert isinstance(turns, dict) and isinstance(turns["macro"], dict)
    assert isinstance(segments, dict) and isinstance(segments["macro"], list)
    turns["macro"].update(
        input_manifest={"changed": True}, input_sha256=input_hash({"changed": True})
    )
    segments["macro"][-1] = deepcopy(turns["macro"])
    state.context.save_checkpoint(checkpoint)
    context = resumed(state, state.context)
    with pytest.raises(CoreError):
        await executor.complete(
            context, slot="macro", input_manifest={"changed": True}, prompt="合成提示"
        )
    assert state.backend.factories == 1


async def test_deleted_slot_indexes_cannot_turn_existing_intent_into_fresh_paid_request(
    tmp_path: Path,
) -> None:
    state = harness(tmp_path)
    executor = ModelTurnExecutor(
        state.cassettes, state.logs, state.workspace, manager_factory=state.backend.factory
    )
    await executor.complete(state.context, slot="macro", input_manifest=MANIFEST, prompt="合成提示")
    checkpoint = deepcopy(state.context.run.checkpoint)
    checkpoint["model_turns"], checkpoint["model_turn_segments"] = {}, {}
    state.context.save_checkpoint(checkpoint)
    context = resumed(state, state.context)
    with pytest.raises(CoreError):
        await executor.complete(context, slot="macro", input_manifest=MANIFEST, prompt="合成提示")
    assert state.backend.factories == 1 and state.backend.calls.count("session/prompt") == 1


async def test_old_completed_checkpoint_cannot_hide_new_round_armed_ancestor(
    tmp_path: Path,
) -> None:
    state = harness(tmp_path)
    executor = ModelTurnExecutor(
        state.cassettes, state.logs, state.workspace, manager_factory=state.backend.factory
    )
    await executor.complete(state.context, slot="macro", input_manifest=MANIFEST, prompt="旧轮")
    old_checkpoint = deepcopy(state.context.run.checkpoint)
    second = new_round(state, state.context)
    state.backend.prompt_lost = True
    with pytest.raises(CoreError):
        await executor.complete(second, slot="macro", input_manifest=MANIFEST, prompt="修订轮")
    assert state.backend.calls.count("session/prompt") == 2
    second.save_checkpoint(old_checkpoint)
    third = resumed(state, second)
    state.backend.prompt_lost = False
    with pytest.raises(CoreError):
        await executor.complete(third, slot="macro", input_manifest=MANIFEST, prompt="修订轮")
    assert state.backend.factories == 2 and state.backend.calls.count("session/prompt") == 2
