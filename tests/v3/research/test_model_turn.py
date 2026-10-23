"""模型原件先于业务解析持久化，恢复只重放或观察，不重复付费。"""

from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.research.model_turn import ModelTurnExecutor

from .test_model_turn_support import MANIFEST, frames, harness, new_round, resumed


async def test_success_is_recorded_logged_and_replayed_without_any_factory(tmp_path: Path) -> None:
    value = harness(tmp_path)
    executor = ModelTurnExecutor(
        value.cassettes, value.logs, value.workspace, manager_factory=value.backend.factory
    )
    first = await executor.complete(
        value.context, slot="macro", input_manifest=MANIFEST, prompt="合成提示"
    )
    assert first.result.output == {"unvalidated_business": True}
    assert len(value.logs.read(first.result.session_id)) == 4
    current = value.context.run.checkpoint["model_turns"]
    assert isinstance(current, dict) and isinstance(current["macro"], dict)
    assert current["macro"]["turn_recorded"] is True
    context = resumed(value, value.context)
    offline = ModelTurnExecutor(value.cassettes, value.logs, value.workspace)
    second = await offline.complete(
        context, slot="macro", input_manifest=MANIFEST, prompt="合成提示"
    )
    assert second.result == first.result and second.input_sha256 == first.input_sha256
    assert second.cassette_id != first.cassette_id
    assert value.backend.factories == 1 and value.backend.calls.count("session/prompt") == 1


async def test_send_snapshot_cursor_is_saved_before_prompt_not_local_log_length(
    tmp_path: Path,
) -> None:
    value = harness(tmp_path)
    value.backend.history["external-session"] = frames("old-request", 0, 0)

    def before_prompt() -> None:
        slots = value.context.run.checkpoint["model_turns"]
        assert isinstance(slots, dict) and isinstance(slots["macro"], dict)
        assert slots["macro"]["observed_baseline"] == 3

    value.backend.on_prompt = before_prompt
    result = await ModelTurnExecutor(
        value.cassettes, value.logs, value.workspace, manager_factory=value.backend.factory
    ).complete(
        value.context,
        slot="macro",
        input_manifest=MANIFEST,
        prompt="合成提示",
        session_id="external-session",
    )
    assert result.result.baseline == 3 and result.result.user_seq == 5
    assert value.backend.calls == ["session/prompt"]


async def test_lost_prompt_ack_resumes_by_observation_without_posting(tmp_path: Path) -> None:
    value = harness(tmp_path)
    value.backend.prompt_lost = True
    executor = ModelTurnExecutor(
        value.cassettes, value.logs, value.workspace, manager_factory=value.backend.factory
    )
    with pytest.raises(CoreError):
        await executor.complete(
            value.context, slot="macro", input_manifest=MANIFEST, prompt="合成提示"
        )
    context = resumed(value, value.context)
    result = await executor.complete(
        context, slot="macro", input_manifest=MANIFEST, prompt="合成提示"
    )
    assert result.result.output == {"unvalidated_business": True}
    assert value.backend.calls.count("session/prompt") == 1
    assert value.backend.calls.count("session/create") == 1
    assert len(value.backend.follows) == 2


async def test_lost_session_create_ack_never_creates_or_prompts_again(tmp_path: Path) -> None:
    value = harness(tmp_path)
    value.backend.create_lost = True
    executor = ModelTurnExecutor(
        value.cassettes, value.logs, value.workspace, manager_factory=value.backend.factory
    )
    with pytest.raises(CoreError):
        await executor.complete(
            value.context, slot="macro", input_manifest=MANIFEST, prompt="合成提示"
        )
    context = resumed(value, value.context)
    with pytest.raises(CoreError):
        await executor.complete(context, slot="macro", input_manifest=MANIFEST, prompt="合成提示")
    assert value.backend.calls == ["workspace/create", "session/create"]
    assert len(value.backend.follows) == 1


async def test_completed_owner_outside_new_round_is_archived_and_new_prompt_sent(
    tmp_path: Path,
) -> None:
    value = harness(tmp_path)
    executor = ModelTurnExecutor(
        value.cassettes, value.logs, value.workspace, manager_factory=value.backend.factory
    )
    first = await executor.complete(
        value.context, slot="macro", input_manifest=MANIFEST, prompt="旧轮"
    )
    context = new_round(value, value.context)
    second = await executor.complete(
        context, slot="macro", input_manifest={"revised": True}, prompt="新轮"
    )
    assert first.result.request_id != second.result.request_id
    assert value.backend.calls.count("session/prompt") == 2
    history = context.run.checkpoint["model_turn_history"]
    assert isinstance(history, dict) and isinstance(history["macro"], list)
    assert len(history["macro"]) == 1
