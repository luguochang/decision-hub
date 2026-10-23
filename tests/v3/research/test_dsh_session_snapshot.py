"""已知事件结构在模型副作用之前检查，恢复页使用同一验证。"""

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.research.dsh_session import DshSessionManager, PromptIntent
from packages.core_v3.research.state_machine import JsonValue

from .test_dsh_session import FakeConnection, event, snapshot

BAD_DATA: list[tuple[str, JsonValue]] = [
    ("turn/start", None),
    ("turn/start", {}),
    ("turn/start", {"turn": True}),
    ("step/start", {"turn": 1, "step": False}),
    ("turn/end", {"turn": True, "reason": {"kind": "completed"}}),
    ("turn/end", {"turn": 1, "reason": None}),
    (
        "assistant/message",
        {"turn": True, "step": 0, "message": {"content": [{"type": "text", "text": "{}"}]}},
    ),
    ("assistant/message", {"turn": 1, "step": 0, "message": {"content": "not-list"}}),
    ("user/message", {"source": []}),
]


@pytest.mark.parametrize("kind,data", BAD_DATA)
async def test_known_malformed_snapshot_never_posts(kind: str, data: JsonValue) -> None:
    record: dict[str, JsonValue] = {
        "type": "event",
        "event": {
            "type": kind,
            "seq": 1,
            "time": 0,
            "data": data,
        },
    }
    connection = FakeConnection([snapshot([record], cursor=1)])
    intent = PromptIntent("session-1", "request-1", "合成研究", "stream-1")
    with pytest.raises(CoreError):
        await DshSessionManager(connection).complete(intent, send=True, timeout=0.01)
    assert connection.calls == []


async def test_known_malformed_restoration_page_is_explicit_failure() -> None:
    connection = FakeConnection(
        [
            snapshot(
                [
                    event("plugin/scalar", 2, {"synthetic": True}),
                ],
                2,
                True,
            )
        ],
        [
            {
                "records": [
                    {
                        "type": "event",
                        "event": {
                            "type": "assistant/message",
                            "seq": 1,
                            "time": 0,
                            "data": {"turn": True, "step": 0, "message": {"content": []}},
                        },
                    }
                ],
                "hasMore": False,
            }
        ],
    )
    intent = PromptIntent("session-1", "request-1", "合成研究", "stream-1")
    with pytest.raises(CoreError) as caught:
        await DshSessionManager(connection).complete(intent, send=False, timeout=0.01)
    assert caught.value.context.get("reason") == "invalid_sequence_or_turn"
    assert [method for method, _, _ in connection.calls] == ["session/page"]
