"""事件逐槽只读归属检查；不借伪 Context 调执行壳私有方法。"""

from dataclasses import replace

from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.model_turn_models import ModelTurnExecution, canonical, invalid
from packages.core_v3.research.model_turn_store import TurnStore, mapping, parse, recorded_namespace
from packages.core_v3.research.state_machine import JsonValue, ResearchRun, ResearchStage


def authority(run: ResearchRun, executions: ExecutionStore) -> None:
    if executions.store.get_run(run.run_id) != run:
        raise invalid("event_research_authority_changed")


def ancestors(
    run: ResearchRun, stage: ResearchStage, owner: str, executions: ExecutionStore
) -> set[str]:
    seen: set[str] = set()
    while owner not in seen:
        seen.add(owner)
        item = executions.get_attempt(owner)
        if item.run_id != run.run_id or item.stage is not stage:
            raise invalid("event_turn_foreign_owner")
        if item.previous_attempt_id is None:
            return seen
        owner = item.previous_attempt_id
    raise invalid("event_turn_owner_cycle")


def completed_owner(run: ResearchRun, stage: ResearchStage, executions: ExecutionStore) -> str:
    item = executions.latest_attempt(run.run_id, stage)
    if item is None or item.status != "completed" or item.finished_at is None:
        raise invalid("event_turn_latest_owner_not_completed")
    return item.attempt_id


def parent(store: TurnStore, previous: ModelTurnExecution, item: ModelTurnExecution) -> None:
    fixed = (
        "run_id",
        "symbol",
        "horizon",
        "as_of",
        "stage",
        "slot",
        "input_manifest",
        "input_sha256",
        "workspace_path",
        "preset",
        "requested_session_id",
    )
    expected = (
        previous.intent
        if item.mode == "replay"
        else replace(previous.intent, baseline=store.baseline(previous))
    )
    if (
        item.parent_cassette_id != previous.cassette_id
        or any(getattr(previous, key) != getattr(item, key) for key in fixed)
        or item.mode == "send"
        or item.intent != expected
        or item.send != (previous.send if item.mode == "replay" else False)
    ):
        raise invalid("event_turn_parent_mismatch")


def orphan_armed(
    run: ResearchRun,
    stage: ResearchStage,
    slot: str,
    owners: set[str],
    referenced: set[str],
    cassettes: CassetteStore,
) -> None:
    from packages.core_v3.errors import CoreError, ErrorCode

    for owner in owners:
        key = recorded_namespace(run.run_id, stage, slot, owner)
        if key in referenced:
            continue
        try:
            cassettes.load(key + ":model-turn-intent", 0)
            cassettes.load(key + ":model-turn-armed", 0)
        except CoreError as error:
            if error.code is ErrorCode.CASSETTE_NOT_FOUND:
                continue
            raise
        raise invalid("event_turn_unreferenced_armed_ancestor")


def load_segments(
    run: ResearchRun,
    *,
    stage: ResearchStage,
    slot: str,
    binding: dict[str, JsonValue],
    prompt: str,
    executions: ExecutionStore,
    store: TurnStore,
) -> tuple[ModelTurnExecution, ...]:
    owner = completed_owner(run, stage, executions)
    lineage = ancestors(run, stage, owner, executions)
    values = mapping(run.checkpoint.get("model_turn_segments")).get(slot)
    if not isinstance(values, list) or not values:
        raise invalid("event_turn_segments_missing")
    result = tuple(parse(value) for value in values)
    seen: set[str] = set()
    previous: ModelTurnExecution | None = None
    for item in result:
        store.verify_recorded(item)
        if (
            (item.run_id, item.symbol, item.horizon, item.as_of, item.stage, item.slot)
            != (run.run_id, run.symbol, run.horizon, run.as_of, stage, slot)
            or item.attempt_id not in lineage
            or item.cassette_id in seen
            or canonical(item.input_manifest) != canonical(binding)
            or item.intent.text != prompt
            or item.requested_session_id is not None
            or not store.is_armed(item)
        ):
            raise invalid("event_turn_binding_mismatch")
        if previous is None:
            if item.mode != "send" or not item.send or item.parent_cassette_id is not None:
                raise invalid("event_turn_initial_segment_invalid")
        else:
            parent(store, previous, item)
            if previous.attempt_id not in ancestors(run, stage, item.attempt_id, executions):
                raise invalid("event_turn_parent_owner_mismatch")
        previous = item
        seen.add(item.cassette_id)
    current = result[-1]
    if (
        current.attempt_id != owner
        or not current.turn_recorded
        or mapping(run.checkpoint.get("model_turns")).get(slot) != values[-1]
    ):
        raise invalid("event_turn_current_owner_mismatch")
    orphan_armed(run, stage, slot, lineage, seen, store.cassettes)
    return result
