"""事件日志的去重、请求关联和严格终稿边界。"""

from copy import deepcopy

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.research.dsh_events import EventJournal
from packages.core_v3.research.state_machine import JsonValue


def record(kind: str, seq: int, data: JsonValue) -> dict[str, JsonValue]:
    return {"type": "event", "event": {"type": kind, "seq": seq, "time": 0, "data": data}}


def journal_with_output(text: str) -> EventJournal:
    journal = EventJournal()
    journal.add(
        [
            record("turn/start", 0, {"turn": 1}),
            record("step/start", 1, {"turn": 1, "step": 0}),
            record("user/message", 2, {"source": {"kind": "user", "rpcId": "request"}}),
            record(
                "assistant/message",
                3,
                {"turn": 1, "step": 0, "message": {"content": [{"type": "text", "text": text}]}},
            ),
            record("turn/end", 4, {"turn": 1, "reason": {"kind": "completed"}}),
        ]
    )
    return journal


@pytest.mark.parametrize("text", ['{"nested":[1e999]}', '{"a":{"x":1,"x":2}}', "{} trailing"])
def test_noncanonical_json_cannot_be_a_final_result(text: str) -> None:
    with pytest.raises(CoreError):
        journal_with_output(text).completed("session", "request", -1)


def test_merge_extensible_scalar_event_does_not_break_proof() -> None:
    journal = journal_with_output("{}")
    journal.add([record("plugin/custom-scalar", 5, "known source fact")])
    result = journal.completed("session", "request", -1)
    assert result is not None and result.output == {}


def test_event_prefix_cannot_be_changed_and_returned_events_are_detached() -> None:
    journal = journal_with_output('{"ok":true}')
    result = journal.completed("session", "request", -1)
    assert result is not None
    result.events[0]["type"] = "modified-return-value"
    assert journal.events[0]["type"] == "turn/start"
    changed = deepcopy(journal.events[0])
    changed["data"] = {"turn": 2}
    with pytest.raises(CoreError):
        journal.add([{"type": "event", "event": changed}])


@pytest.mark.parametrize("kind", ["injection", "goal", "system"])
def test_non_user_source_cannot_claim_request_identity(kind: str) -> None:
    journal = journal_with_output("{}")
    journal.events[2]["data"] = {"source": {"kind": kind, "rpcId": "request"}}
    assert journal.completed("session", "request", -1) is None


def test_duplicate_prompt_occurrences_cannot_choose_a_convenient_success() -> None:
    journal = journal_with_output("{}")
    journal.add(
        [
            record("turn/start", 5, {"turn": 2}),
            record("user/message", 6, {"source": {"kind": "user", "rpcId": "request"}}),
        ]
    )
    with pytest.raises(CoreError):
        journal.completed("session", "request", -1)


def test_step_start_can_restore_turn_when_turn_start_is_outside_page() -> None:
    journal = journal_with_output("{}")
    del journal.events[0]
    result = journal.completed("session", "request", -1)
    assert result is not None and result.turn == 1


def test_later_wrong_turn_assistant_cannot_replace_correlated_final() -> None:
    journal = journal_with_output('{"right":true}')
    journal.add(
        [
            record(
                "assistant/message",
                5,
                {
                    "turn": 2,
                    "step": 0,
                    "message": {"content": [{"type": "text", "text": '{"wrong":true}'}]},
                },
            )
        ]
    )
    result = journal.completed("session", "request", -1)
    assert result is not None and result.output == {"right": True}


@pytest.mark.parametrize("opening", ["other_turn", "repeated_turn", "other_step"])
def test_unclosed_turn_cannot_be_rebound_to_a_convenient_assistant(opening: str) -> None:
    records = [
        record("turn/start", 0, {"turn": 1}),
        record("user/message", 1, {"source": {"kind": "user", "rpcId": "request"}}),
        record(
            "step/start" if opening == "other_step" else "turn/start",
            2,
            {"turn": 1 if opening == "repeated_turn" else 2, "step": 0},
        ),
        record(
            "assistant/message",
            3,
            {"turn": 1, "step": 0, "message": {"content": [{"type": "text", "text": "{}"}]}},
        ),
        record("turn/end", 4, {"turn": 1, "reason": {"kind": "completed"}}),
    ]
    journal = EventJournal()
    with pytest.raises(CoreError):
        journal.add(records)
        journal.completed("session", "request", -1)


@pytest.mark.parametrize("truncated", [False, True])
def test_result_keeps_observed_turn_anchor_before_baseline(truncated: bool) -> None:
    journal = journal_with_output('{"ok":true}')
    if truncated:
        del journal.events[0]
    result = journal.completed("session", "request", 1)
    assert result is not None
    assert result.events[0]["seq"] == (1 if truncated else 0)
    rebuilt = EventJournal()
    rebuilt.add([{"type": "event", "event": event} for event in result.events])
    assert rebuilt.completed("session", "request", 1) == result
