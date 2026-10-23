"""从原生追加事件中证明请求归属、完整终稿与 turn 完成。"""

import json
import math
from copy import deepcopy
from dataclasses import dataclass
from typing import cast

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.state_machine import JsonValue

PROVIDER_CREDENTIAL_ERRORS = frozenset({"MISSING_CREDENTIAL", "INVALID_CREDENTIAL"})


def invalid(reason: str) -> CoreError:
    return CoreError(ErrorCode.STAGE_TRANSITION_INVALID, "DSH 会话证据无效", reason=reason)


def failed_turn(reason: dict[str, JsonValue], request_id: str) -> CoreError:
    failure = reason.get("error")
    code = failure.get("code") if isinstance(failure, dict) else None
    context: dict[str, object] = {"reason": "turn_ended_error", "request_id": request_id}
    if isinstance(code, str) and code in PROVIDER_CREDENTIAL_ERRORS:
        context["provider_error_code"] = code
    return CoreError(ErrorCode.STAGE_TRANSITION_INVALID, "DSH 模型请求失败。", **context)


def object_value(value: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise invalid("expected_object")
    return value


def integer(value: JsonValue, *, minimum: int = 0) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise invalid("invalid_sequence_or_turn")
    return value


def history_records(value: JsonValue) -> list[dict[str, JsonValue]]:
    if not isinstance(value, list):
        raise invalid("invalid_history_records")
    return [object_value(record) for record in value]


def record_seq(record: dict[str, JsonValue]) -> int:
    if record.get("type") not in {"event", "chunks"}:
        raise invalid("invalid_history_record")
    return integer(object_value(record.get("event")).get("seq"))


def _validate_event(event: dict[str, JsonValue]) -> None:
    kind = event.get("type")
    if not isinstance(kind, str) or not kind:
        raise invalid("invalid_event_type")
    if kind not in {"turn/start", "step/start", "turn/end", "user/message", "assistant/message"}:
        return
    data = object_value(event.get("data"))
    if kind != "user/message":
        integer(data.get("turn"))
    if kind in {"step/start", "assistant/message"}:
        integer(data.get("step"))
    if kind == "turn/end":
        reason = object_value(data.get("reason")).get("kind")
        if not isinstance(reason, str) or not reason:
            raise invalid("invalid_turn_end_reason")
    if kind == "user/message" and "source" in data:
        object_value(data["source"])
    if kind == "assistant/message":
        content = object_value(data.get("message")).get("content")
        if not isinstance(content, list):
            raise invalid("invalid_assistant_content")
        for block_value in content:
            block = object_value(block_value)
            if not isinstance(block.get("type"), str):
                raise invalid("invalid_content_block")
            if block["type"] == "text" and not isinstance(block.get("text"), str):
                raise invalid("invalid_text_block")
        if "interrupted" in data and data["interrupted"] is not True:
            raise invalid("invalid_interrupted_marker")
        if "usage" in data:
            object_value(data["usage"])


def _validate_turn_intervals(events: list[dict[str, JsonValue]]) -> None:
    active: int | None = None
    for event in events:
        kind = event["type"]
        if kind not in {"turn/start", "step/start", "turn/end", "assistant/message"}:
            continue
        turn = integer(object_value(event.get("data")).get("turn"))
        if kind == "turn/start":
            if active is not None:
                raise invalid("overlapping_turn_start")
            active = turn
        elif kind == "step/start":
            if active is not None and turn != active:
                raise invalid("step_outside_active_turn")
            # 截断历史窗口可从 step/start 恢复所属 turn。
            active = turn
        elif kind == "assistant/message":
            if active is not None and turn != active:
                raise invalid("assistant_outside_active_turn")
        else:
            if active is not None and turn != active:
                raise invalid("end_outside_active_turn")
            active = None


def _unique_pairs(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON property")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON constant: {value}")


def _finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite JSON number")
    return number


def _output(data: dict[str, JsonValue]) -> tuple[str, dict[str, JsonValue]]:
    content = object_value(data.get("message")).get("content")
    if not isinstance(content, list) or data.get("interrupted"):
        raise invalid("missing_or_interrupted_assistant")
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            part = block.get("text")
            if not isinstance(part, str):
                raise invalid("invalid_text_block")
            parts.append(part)
    text = "".join(parts)
    if not text.strip():
        raise invalid("empty_assistant_output")
    try:
        decoded = cast(
            JsonValue,
            json.loads(
                text,
                object_pairs_hook=_unique_pairs,
                parse_constant=_reject_constant,
                parse_float=_finite_float,
            ),
        )
    except (ValueError, RecursionError) as error:
        raise invalid("assistant_not_strict_json") from error
    return text, object_value(decoded)


@dataclass(frozen=True)
class DshTurnResult:
    """events 保留已观测至 end_seq 的原始事件，包含 baseline 前的真实归属锚。"""

    session_id: str
    request_id: str
    turn: int
    baseline: int
    user_seq: int
    assistant_seq: int
    end_seq: int
    text: str
    output: dict[str, JsonValue]
    events: tuple[dict[str, JsonValue], ...]
    usage: tuple[dict[str, JsonValue], ...]


class EventJournal:
    def __init__(self) -> None:
        self.events: dict[int, dict[str, JsonValue]] = {}

    def add(self, records: list[dict[str, JsonValue]]) -> None:
        for record in records:
            seq = record_seq(record)
            if record["type"] == "chunks":
                continue
            event = object_value(record["event"])
            _validate_event(event)
            previous = self.events.get(seq)
            if previous is not None and previous != event:
                raise invalid("event_prefix_changed")
            self.events[seq] = deepcopy(event)
        _validate_turn_intervals([event for _, event in sorted(self.events.items())])

    def completed(self, session_id: str, request_id: str, baseline: int) -> DshTurnResult | None:
        ordered = sorted(self.events.items())
        current_turn: int | None = None
        matches: list[tuple[int, int]] = []
        for seq, event in ordered:
            kind = event["type"]
            if kind not in {"turn/start", "step/start", "turn/end", "user/message"}:
                continue
            data = object_value(event.get("data"))
            if kind in {"turn/start", "step/start"}:
                current_turn = integer(data.get("turn"))
            elif kind == "turn/end":
                current_turn = None
            elif kind == "user/message" and seq > baseline:
                source = data.get("source")
                if (
                    isinstance(source, dict)
                    and source.get("kind") == "user"
                    and source.get("rpcId") == request_id
                ):
                    if current_turn is None:
                        raise invalid("user_turn_unproven")
                    matches.append((seq, current_turn))
        if len(matches) > 1:
            raise invalid("duplicate_prompt_occurrence")
        if not matches:
            return None
        user_seq, turn = matches[0]
        after = [(seq, event) for seq, event in ordered if seq > user_seq]
        ends = [
            (seq, event)
            for seq, event in after
            if event["type"] == "turn/end" and object_value(event.get("data")).get("turn") == turn
        ]
        if not ends:
            return None
        return self._result(session_id, request_id, baseline, user_seq, turn, ends[0], after)

    def _result(
        self,
        session_id: str,
        request_id: str,
        baseline: int,
        user_seq: int,
        turn: int,
        ending: tuple[int, dict[str, JsonValue]],
        after: list[tuple[int, dict[str, JsonValue]]],
    ) -> DshTurnResult:
        end_seq, end = ending
        ending_reason = object_value(object_value(end.get("data")).get("reason"))
        reason = ending_reason.get("kind")
        if reason == "aborted":
            raise CoreError(
                ErrorCode.DSH_SESSION_CANCELLED, "DSH 研究会话已取消", request_id=request_id
            )
        if reason != "completed":
            if reason == "error":
                raise failed_turn(ending_reason, request_id)
            raise invalid(f"turn_ended_{reason}")
        assistants = [
            (seq, event)
            for seq, event in after
            if seq < end_seq
            and event["type"] == "assistant/message"
            and object_value(event.get("data")).get("turn") == turn
        ]
        if not assistants:
            raise invalid("completed_without_assistant")
        assistant_seq, assistant = assistants[-1]
        text, output = _output(object_value(assistant.get("data")))
        usage = tuple(
            deepcopy(object_value(object_value(event.get("data"))["usage"]))
            for _, event in assistants
            if "usage" in object_value(event.get("data"))
        )
        events = tuple(
            deepcopy(event) for seq, event in sorted(self.events.items()) if seq <= end_seq
        )
        return DshTurnResult(
            session_id,
            request_id,
            turn,
            baseline,
            user_seq,
            assistant_seq,
            end_seq,
            text,
            output,
            events,
            usage,
        )
