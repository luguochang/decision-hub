"""公开事件原生槽位只读工厂；不把原答成功当业务或许可成功。"""

from dataclasses import dataclass
from pathlib import Path

from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.dsh_events import DshTurnResult, integer
from packages.core_v3.research.event_turn_replay import replay_segments
from packages.core_v3.research.event_turn_segments import authority, load_segments
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.model_turn_models import ModelTurnExecution, canonical, invalid
from packages.core_v3.research.model_turn_store import TurnStore
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import JsonValue, ResearchRun, ResearchStage


@dataclass(frozen=True)
class RecordedEventTurnProof:
    execution: ModelTurnExecution
    result: DshTurnResult
    segments: tuple[ModelTurnExecution, ...]


async def verify_event_turn(
    run: ResearchRun,
    *,
    stage: ResearchStage,
    slot: str,
    binding: dict[str, JsonValue],
    prompt: str,
    executions: ExecutionStore,
    cassettes: CassetteStore,
    session_logs: SessionLogStore,
    workspace_path: Path,
    preset: str = "decision-hub-v3",
) -> RecordedEventTurnProof:
    authority(run, executions)
    if executions.db_path != cassettes.db_path or session_logs.db_path != executions.db_path:
        raise invalid("event_turn_store_mismatch")
    segments = load_segments(
        run,
        stage=stage,
        slot=slot,
        binding=binding,
        prompt=prompt,
        executions=executions,
        store=TurnStore(cassettes, str(workspace_path.resolve()), preset),
    )
    result = await replay_segments(cassettes, segments)
    logs = {entry.event_seq: entry.event for entry in session_logs.read(result.session_id)}
    if any(canonical(logs.get(integer(e.get("seq")))) != canonical(e) for e in result.events):
        raise invalid("event_turn_log_prefix_mismatch")
    authority(run, executions)
    if segments != load_segments(
        run,
        stage=stage,
        slot=slot,
        binding=binding,
        prompt=prompt,
        executions=executions,
        store=TurnStore(cassettes, str(workspace_path.resolve()), preset),
    ):
        raise invalid("event_turn_owner_changed")
    return RecordedEventTurnProof(segments[-1], result, segments)
