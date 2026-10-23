"""读取既有模型原件不借用其他阶段的StageContext权限。"""

from pathlib import Path
from unittest.mock import patch

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.research.model_turn import ModelTurnExecutor
from packages.core_v3.research.model_turn_store import TurnStore
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import ResearchStage

from .test_model_turn_support import MANIFEST, harness


async def test_recorded_original_is_readable_after_stage_completed_without_relaxing_context(
    tmp_path: Path,
) -> None:
    env = harness(tmp_path)
    executor = ModelTurnExecutor(
        env.cassettes, env.logs, env.workspace, manager_factory=env.backend.factory
    )
    await executor.complete(env.context, slot="macro", input_manifest=MANIFEST, prompt="合成")
    execution = executor.store.current(env.context, "macro")
    assert execution is not None
    run = env.executions.complete(
        env.context.attempt_id,
        ResearchStage.PLAN,
        env.context.run.checkpoint,
        env.context.run.version,
    )
    attempt = env.executions.begin(run)
    context = StageContext(env.executions, run, attempt.attempt_id)
    with pytest.raises(CoreError):
        context.get_attempt(execution.attempt_id)
    with patch.object(
        env.cassettes, "append", side_effect=AssertionError("readonly verifier wrote")
    ):
        executor.store.verify_recorded(execution)
    with pytest.raises(CoreError):
        executor.store.verify_recorded(execution.model_copy(update={"input_sha256": "0" * 64}))
    wrong = TurnStore(env.cassettes, str(env.workspace / "other"), "decision-hub-v3")
    with pytest.raises(CoreError):
        wrong.verify_recorded(execution)
