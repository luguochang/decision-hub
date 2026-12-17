"""事件 proof 使用真实临时轮次壳/合成原生连接；绝不连接实际 DSH。"""

from pathlib import Path

from packages.core_v3.research.model_turn import ModelTurnExecutor
from packages.core_v3.research.state_machine import ResearchStage
from tests.v3.research.test_model_turn_support import MANIFEST, harness


async def test_event_public_turn_factory_rebuilds_the_original_native_turn_without_factory(
    tmp_path: Path,
) -> None:
    from packages.core_v3.research.event_turn_proof import verify_event_turn

    env = harness(tmp_path)
    recorded = await ModelTurnExecutor(
        env.cassettes,
        env.logs,
        env.workspace,
        manager_factory=env.backend.factory,
    ).complete(
        env.context, slot="event:forecast:macro", input_manifest=MANIFEST, prompt="SYNTHETIC"
    )
    run = env.executions.complete(
        env.context.attempt_id,
        ResearchStage.PLAN,
        env.context.run.checkpoint,
        env.context.run.version,
    )
    calls = tuple(env.backend.calls)
    proof = await verify_event_turn(
        run,
        stage=ResearchStage.FORECAST,
        slot="event:forecast:macro",
        binding=MANIFEST,
        prompt="SYNTHETIC",
        executions=env.executions,
        cassettes=env.cassettes,
        session_logs=env.logs,
        workspace_path=env.workspace,
    )
    assert proof.result == recorded.result
    assert proof.execution.cassette_id == recorded.cassette_id
    assert len(proof.segments) == 1 and tuple(env.backend.calls) == calls
    assert proof.result.output == {"unvalidated_business": True}
