"""检查点是索引，身份和真实基线另由不可变 cassette 原件绑定。"""

import base64
import hashlib
from dataclasses import replace
from typing import cast

from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.cassette_storage import CassetteStore, RequestData, ResponseData
from packages.core_v3.research.dsh_events import integer
from packages.core_v3.research.dsh_wire import decode_object
from packages.core_v3.research.model_turn_models import (
    ModelTurnExecution,
    canonical,
    input_hash,
    invalid,
)
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue, ResearchStage


def namespace(context: StageContext, slot: str, attempt_id: str) -> str:
    if context.run.stage is None:
        raise invalid("model_turn_stage_missing")
    return recorded_namespace(context.run.run_id, context.run.stage, slot, attempt_id)


def recorded_namespace(run_id: str, stage: ResearchStage, slot: str, attempt_id: str) -> str:
    run = hashlib.sha256(run_id.encode()).hexdigest()
    role = hashlib.sha256(slot.encode()).hexdigest()
    return f"model-turn:{run}:{stage}:{role}:{attempt_id}"


def mapping(value: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise invalid("invalid_model_turn_mapping")
    return value


def dump(execution: ModelTurnExecution) -> dict[str, JsonValue]:
    return cast(dict[str, JsonValue], execution.model_dump(mode="json"))


def parse(value: JsonValue) -> ModelTurnExecution:
    try:
        return ModelTurnExecution.model_validate_json(canonical(value))
    except (ValidationError, ValueError, TypeError) as error:
        raise invalid("invalid_saved_model_turn") from error


def lineage(context: StageContext, attempt_id: str) -> set[str]:
    result: set[str] = set()
    while attempt_id not in result:
        result.add(attempt_id)
        owner = context.get_attempt(attempt_id)
        if owner.previous_attempt_id is None:
            return result
        attempt_id = owner.previous_attempt_id
    raise invalid("model_turn_attempt_cycle")


def same_round(context: StageContext, execution: ModelTurnExecution) -> bool:
    if execution.attempt_id in lineage(context, context.attempt_id):
        return True
    if context.get_attempt(execution.attempt_id).status == "completed":
        return False
    raise invalid("model_turn_owner_outside_lineage")


class TurnStore:
    def __init__(self, cassettes: CassetteStore, workspace: str, preset: str) -> None:
        self.cassettes, self.workspace, self.preset = cassettes, workspace, preset

    def _request(self, kind: str, value: dict[str, JsonValue]) -> RequestData:
        return RequestData(
            method="MODEL_TURN",
            url=f"dsh://logical/model-turn-{kind}",
            headers=(),
            body_b64=base64.b64encode(canonical(value).encode()).decode(),
        )

    def _read(
        self, execution: ModelTurnExecution, kind: str
    ) -> tuple[RequestData, dict[str, JsonValue]] | None:
        try:
            exchange = self.cassettes.load(f"{execution.cassette_id}:model-turn-{kind}", 0)
        except CoreError as error:
            if error.code is ErrorCode.CASSETTE_NOT_FOUND:
                return None
            raise
        if (
            exchange.response is None
            or exchange.response.status != 200
            or exchange.error is not None
        ):
            raise invalid("model_turn_original_invalid")
        return exchange.request, decode_object(
            base64.b64decode(exchange.response.body_b64, validate=True)
        )

    def _append(
        self,
        execution: ModelTurnExecution,
        kind: str,
        request: RequestData,
        value: dict[str, JsonValue],
    ) -> None:
        self.cassettes.append(
            f"{execution.cassette_id}:model-turn-{kind}",
            request,
            response=ResponseData(
                status=200,
                headers=(),
                body_b64=base64.b64encode(canonical(value).encode()).decode(),
            ),
        )

    def pin_intent(self, execution: ModelTurnExecution) -> None:
        if self._read(execution, "intent") is not None:
            raise invalid("model_turn_cassette_reused")
        self._append(execution, "intent", self._request("intent", dump(execution)), {"saved": True})

    def verify(self, context: StageContext, execution: ModelTurnExecution) -> None:
        run = context.run
        if (
            execution.run_id,
            execution.symbol,
            execution.horizon,
            execution.as_of,
            execution.stage,
        ) != (run.run_id, run.symbol, run.horizon, run.as_of, run.stage):
            raise invalid("model_turn_identity_mismatch")
        context.get_attempt(execution.attempt_id)
        self.verify_recorded(execution)

    def verify_recorded(self, execution: ModelTurnExecution) -> None:
        """只核既有原件；调用方另核实际研究、最新阶段owner及父链。"""
        if (execution.workspace_path, execution.preset) != (self.workspace, self.preset):
            raise invalid("model_turn_configuration_mismatch")
        if execution.cassette_id != recorded_namespace(
            execution.run_id, execution.stage, execution.slot, execution.attempt_id
        ):
            raise invalid("model_turn_namespace_mismatch")
        if execution.input_sha256 != input_hash(execution.input_manifest):
            raise invalid("model_turn_input_hash_mismatch")
        initial = execution.model_copy(update={"observed_baseline": None, "turn_recorded": False})
        original = self._read(execution, "intent")
        if (
            original is None
            or original[0] != self._request("intent", dump(initial))
            or original[1] != {"saved": True}
        ):
            raise invalid("model_turn_intent_original_mismatch")
        if not self.is_armed(execution) and (
            execution.observed_baseline is not None or execution.turn_recorded
        ):
            raise invalid("model_turn_unarmed")
        self.baseline(execution)

    def baseline(self, execution: ModelTurnExecution) -> int:
        original = self._read(execution, "baseline")
        if original is None:
            if execution.observed_baseline is not None:
                raise invalid("model_turn_baseline_original_missing")
            return execution.intent.baseline
        request, response = original
        baseline = integer(response.get("baseline"), minimum=-1)
        if (
            not execution.send
            or request != self._request("baseline", {"cassette_id": execution.cassette_id})
            or baseline < execution.intent.baseline
            or execution.observed_baseline not in (None, baseline)
        ):
            raise invalid("model_turn_baseline_mismatch")
        exchange = self.cassettes.load(f"{execution.cassette_id}:dsh-follow:0", 1)
        if exchange.response is None:
            raise invalid("model_turn_snapshot_missing")
        snapshot = mapping(decode_object(base64.b64decode(exchange.response.body_b64))["value"])
        if (
            snapshot.get("type") != "snapshot"
            or mapping(snapshot.get("header")).get("id") != execution.intent.session_id
            or integer(snapshot.get("cursor"), minimum=-1) != baseline
        ):
            raise invalid("model_turn_snapshot_baseline_mismatch")
        return baseline

    def save_baseline(
        self, context: StageContext, execution: ModelTurnExecution, baseline: int
    ) -> None:
        self._append(
            execution,
            "baseline",
            self._request("baseline", {"cassette_id": execution.cassette_id}),
            {"baseline": baseline},
        )
        self.update(context, execution.model_copy(update={"observed_baseline": baseline}))

    def _chain(
        self, context: StageContext, slot: str, values: list[JsonValue]
    ) -> list[ModelTurnExecution]:
        result = [parse(value) for value in values]
        previous: ModelTurnExecution | None = None
        seen: set[str] = set()
        for item in result:
            self.verify(context, item)
            if item.slot != slot or item.cassette_id in seen:
                raise invalid("model_turn_slot_or_segment_mismatch")
            seen.add(item.cassette_id)
            if previous is None:
                if item.mode != "send" or not item.send or item.parent_cassette_id is not None:
                    raise invalid("model_turn_root_segment_invalid")
            else:
                self._parent(previous, item)
            previous = item
        if result and any(
            item.attempt_id not in lineage(context, result[-1].attempt_id) for item in result
        ):
            raise invalid("model_turn_segment_owner_mismatch")
        return result

    def _parent(self, parent: ModelTurnExecution, child: ModelTurnExecution) -> None:
        fields = (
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
        if child.parent_cassette_id != parent.cassette_id or any(
            getattr(child, field) != getattr(parent, field) for field in fields
        ):
            raise invalid("model_turn_parent_mismatch")
        expected = (
            parent.intent
            if child.mode == "replay"
            else replace(parent.intent, baseline=self.baseline(parent))
        )
        if (
            child.mode == "send"
            or child.intent != expected
            or child.send != (parent.send if child.mode == "replay" else False)
        ):
            raise invalid("model_turn_parent_intent_mismatch")

    def current(self, context: StageContext, slot: str) -> ModelTurnExecution | None:
        checkpoint = context.run.checkpoint
        turns = mapping(checkpoint.get("model_turns", {}))
        segments = mapping(checkpoint.get("model_turn_segments", {}))
        histories = mapping(checkpoint.get("model_turn_history", {}))
        history = histories.get(slot, [])
        if not isinstance(history, list):
            raise invalid("invalid_model_turn_history")
        for entry in history:
            archived = mapping(entry)
            values = archived.get("segments")
            if not isinstance(values, list) or not values:
                raise invalid("invalid_model_turn_history")
            chain = self._chain(context, slot, values)
            if parse(archived.get("turn")) != chain[-1]:
                raise invalid("model_turn_history_mismatch")
        values = segments.get(slot, [])
        if not isinstance(values, list):
            raise invalid("invalid_model_turn_segments")
        chain = self._chain(context, slot, values)
        current = turns.get(slot)
        if current is None:
            if chain:
                raise invalid("model_turn_current_missing")
            self._reject_orphan(context, slot)
            return None
        execution = parse(current)
        if not chain or execution != chain[-1]:
            raise invalid("model_turn_current_mismatch")
        self._reject_orphan(context, slot, {item.cassette_id for item in chain})
        return execution

    def _reject_orphan(
        self, context: StageContext, slot: str, referenced: set[str] | None = None
    ) -> None:
        for owner in lineage(context, context.attempt_id):
            cassette_id = namespace(context, slot, owner)
            if referenced is not None and cassette_id in referenced:
                continue
            identifier = cassette_id + ":model-turn-intent"
            try:
                self.cassettes.load(identifier, 0)
                self.cassettes.load(cassette_id + ":model-turn-armed", 0)
            except CoreError as error:
                if error.code is ErrorCode.CASSETTE_NOT_FOUND:
                    continue
                raise
            raise invalid("model_turn_index_missing")

    def _write(self, context: StageContext, execution: ModelTurnExecution, *, append: bool) -> None:
        checkpoint = context.run.checkpoint
        turns: dict[str, JsonValue] = {
            **mapping(checkpoint.get("model_turns", {})),
            execution.slot: dump(execution),
        }
        groups = mapping(checkpoint.get("model_turn_segments", {}))
        old = groups.get(execution.slot, [])
        if not isinstance(old, list) or (not append and not old):
            raise invalid("invalid_model_turn_segments")
        values: list[JsonValue] = (
            [*old, dump(execution)] if append else [*old[:-1], dump(execution)]
        )
        updated_groups: dict[str, JsonValue] = {**groups, execution.slot: values}
        context.save_checkpoint(
            {**checkpoint, "model_turns": turns, "model_turn_segments": updated_groups}
        )

    def start(self, context: StageContext, execution: ModelTurnExecution) -> None:
        self.pin_intent(execution)
        self._write(context, execution, append=True)

    def is_armed(self, execution: ModelTurnExecution) -> bool:
        armed = self._read(execution, "armed")
        if armed is None:
            return False
        if armed != (
            self._request("armed", {"cassette_id": execution.cassette_id}),
            {"armed": True},
        ):
            raise invalid("model_turn_armed_original_invalid")
        return True

    def arm(self, execution: ModelTurnExecution) -> None:
        self._append(
            execution,
            "armed",
            self._request("armed", {"cassette_id": execution.cassette_id}),
            {"armed": True},
        )

    def retire_unarmed(self, context: StageContext, execution: ModelTurnExecution) -> None:
        if self.is_armed(execution):
            raise invalid("model_turn_already_armed")
        checkpoint, slot = context.run.checkpoint, execution.slot
        turns = dict(mapping(checkpoint.get("model_turns", {})))
        groups = dict(mapping(checkpoint.get("model_turn_segments", {})))
        values = groups.get(slot)
        if not isinstance(values, list) or not values:
            raise invalid("invalid_model_turn_segments")
        if len(values) > 1:
            groups[slot], turns[slot] = values[:-1], values[-2]
        else:
            groups.pop(slot)
            turns.pop(slot)
        context.save_checkpoint({**checkpoint, "model_turns": turns, "model_turn_segments": groups})

    def update(self, context: StageContext, execution: ModelTurnExecution) -> None:
        self._write(context, execution, append=False)

    def archive(self, context: StageContext, execution: ModelTurnExecution) -> None:
        checkpoint, slot = context.run.checkpoint, execution.slot
        turns = dict(mapping(checkpoint.get("model_turns", {})))
        segments = dict(mapping(checkpoint.get("model_turn_segments", {})))
        histories = mapping(checkpoint.get("model_turn_history", {}))
        history = histories.get(slot, [])
        if not isinstance(history, list):
            raise invalid("invalid_model_turn_history")
        archived: dict[str, JsonValue] = {"turn": turns.pop(slot), "segments": segments.pop(slot)}
        context.save_checkpoint(
            {
                **checkpoint,
                "model_turns": turns,
                "model_turn_segments": segments,
                "model_turn_history": {**histories, slot: [*history, archived]},
            }
        )
