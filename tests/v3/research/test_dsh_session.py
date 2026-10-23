"""原生会话证据测试；全部输入均为合成事件，不调用模型。"""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.dsh_protocol import DshStream
from packages.core_v3.research.dsh_session import DshSessionManager, PromptIntent
from packages.core_v3.research.state_machine import JsonValue


def event(kind: str, seq: int, data: dict[str, JsonValue]) -> dict[str, JsonValue]:
    return {"type": "event", "event": {"type": kind, "seq": seq, "time": 0, "data": data}}


def turn(
    request_id: str = "request-1", start: int = 1, number: int = 1
) -> list[dict[str, JsonValue]]:
    return [
        event("turn/start", start, {"turn": number}),
        event("user/message", start + 1, {"source": {"kind": "user", "rpcId": request_id}}),
        event(
            "assistant/message",
            start + 2,
            {
                "turn": number,
                "step": 0,
                "message": {"content": [{"type": "text", "text": '{"ok":true}'}]},
                "usage": {"inputTokens": 3, "outputTokens": 4},
            },
        ),
        event("turn/end", start + 3, {"turn": number, "reason": {"kind": "completed"}}),
    ]


def snapshot(
    records: list[dict[str, JsonValue]] | None = None, cursor: int = 0, more: bool = False
) -> dict[str, JsonValue]:
    return {
        "type": "snapshot",
        "header": {"id": "session-1"},
        "cursor": cursor,
        "records": list(records or []),
        "hasMore": more,
    }


class FakeConnection:
    def __init__(
        self, frames: list[dict[str, JsonValue]], pages: list[dict[str, JsonValue]] | None = None
    ) -> None:
        self.frames = list(frames)
        self.pages = list(pages or [])
        self.calls: list[tuple[str, dict[str, JsonValue], str]] = []
        self.order: list[str] = []
        self.closed = False
        self.disconnect = False
        self.results: dict[str, dict[str, JsonValue]] = {}

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        self.order.append(method)
        self.calls.append((method, request, rpc_id))
        if method == "session/page":
            return self.pages.pop(0)
        return self.results.get(method, {"accepted": True})

    @asynccontextmanager
    async def follow(self, session_id: str, stream_id: str) -> AsyncGenerator[DshStream]:
        assert session_id == "session-1"
        assert stream_id == "stream-1"
        self.order.append("follow")
        try:
            yield self
        finally:
            self.closed = True

    async def recv(self) -> dict[str, JsonValue]:
        self.order.append("recv")
        if self.frames:
            return self.frames.pop(0)
        if self.disconnect:
            raise EOFError("synthetic closed stream")
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


@pytest.fixture
def intent() -> PromptIntent:
    return PromptIntent("session-1", "request-1", "合成研究请求", "stream-1")


async def test_follows_before_prompt_and_requires_correlated_completed_turn(
    intent: PromptIntent,
) -> None:
    connection = FakeConnection([snapshot(), *turn()])
    result = await DshSessionManager(connection).complete(intent, send=True, timeout=0.2)
    assert connection.order[:3] == ["follow", "recv", "session/prompt"]
    assert result.output == {"ok": True}
    assert (result.user_seq, result.assistant_seq, result.end_seq) == (2, 3, 4)
    assert result.turn == 1 and result.baseline == 0
    assert result.usage == ({"inputTokens": 3, "outputTokens": 4},)
    assert len(result.events) == 4 and connection.closed
    assert connection.calls == [
        (
            "session/prompt",
            {
                "requestId": "request-1",
                "sessionId": "session-1",
                "mode": "queue",
                "content": [{"type": "text", "text": "合成研究请求"}],
                "clientTimeZone": "Asia/Shanghai",
            },
            "request-1",
        )
    ]


async def test_resume_pages_back_to_user_and_turn_start_without_resending(
    intent: PromptIntent,
) -> None:
    records = turn(start=11)
    connection = FakeConnection(
        [snapshot(records[2:], 14, True)],
        [
            {"records": [records[1]], "hasMore": True},
            {"records": [records[0]], "hasMore": False},
        ],
    )
    result = await DshSessionManager(connection).complete(intent, send=False, timeout=0.2)
    assert result.output == {"ok": True}
    assert [item[0] for item in connection.calls] == ["session/page", "session/page"]
    assert connection.calls[0][1] == {
        "address": {"kind": "session", "sessionId": "session-1"},
        "throughSeq": 14,
        "beforeSeq": 13,
        "maxMessages": 10,
    }
    assert connection.calls[1][1]["beforeSeq"] == 12


async def test_old_turn_and_other_request_cannot_satisfy_intent(intent: PromptIntent) -> None:
    connection = FakeConnection([snapshot(turn("other"), 4)])
    with pytest.raises(CoreError) as error:
        await DshSessionManager(connection).complete(intent, send=False, timeout=0.01)
    assert error.value.code == ErrorCode.DSH_SESSION_TIMEOUT
    assert connection.calls == []


@pytest.mark.parametrize("reason", ["error", "blocked", "max-tokens", "interrupted", "unknown"])
async def test_unsuccessful_turn_is_not_success(intent: PromptIntent, reason: str) -> None:
    records = turn()
    records[-1] = event("turn/end", 4, {"turn": 1, "reason": {"kind": reason}})
    with pytest.raises(CoreError) as error:
        await DshSessionManager(FakeConnection([snapshot(), *records])).complete(intent, send=True)
    assert error.value.code == ErrorCode.STAGE_TRANSITION_INVALID


async def test_aborted_turn_maps_cancelled(intent: PromptIntent) -> None:
    records = turn()
    records[-1] = event("turn/end", 4, {"turn": 1, "reason": {"kind": "aborted"}})
    with pytest.raises(CoreError) as error:
        await DshSessionManager(FakeConnection([snapshot(), *records])).complete(intent, send=True)
    assert error.value.code == ErrorCode.DSH_SESSION_CANCELLED


@pytest.mark.parametrize("body", ["[]", "null", "not json", '{"ok":NaN}', '{"ok":1,"ok":2}'])
async def test_final_assistant_requires_strict_json_object(intent: PromptIntent, body: str) -> None:
    records = turn()
    records[2] = event(
        "assistant/message",
        3,
        {"turn": 1, "step": 0, "message": {"content": [{"type": "text", "text": body}]}},
    )
    with pytest.raises(CoreError):
        await DshSessionManager(FakeConnection([snapshot(), *records])).complete(intent, send=True)


async def test_latest_step_output_used_and_intermediate_text_allowed(intent: PromptIntent) -> None:
    records = turn()
    records[2] = event(
        "assistant/message",
        3,
        {"turn": 1, "step": 0, "message": {"content": [{"type": "text", "text": "先调用工具"}]}},
    )
    records.insert(
        3,
        event(
            "assistant/message",
            4,
            {
                "turn": 1,
                "step": 1,
                "message": {"content": [{"type": "text", "text": '{"final":true}'}]},
            },
        ),
    )
    records[-1] = event("turn/end", 5, {"turn": 1, "reason": {"kind": "completed"}})
    result = await DshSessionManager(FakeConnection([snapshot(), *records])).complete(
        intent, send=True
    )
    assert result.output == {"final": True} and result.assistant_seq == 4


@pytest.mark.parametrize("mode", ["missing", "interrupted", "wrong_turn", "partial_only"])
async def test_incomplete_assistant_cannot_complete(intent: PromptIntent, mode: str) -> None:
    records = turn()
    if mode == "missing":
        records.pop(2)
    elif mode == "partial_only":
        records[2] = event("assistant/chunk", 3, {"turn": 1, "step": 0, "chunk": {"text": "{}"}})
    else:
        records[2] = event(
            "assistant/message",
            3,
            {
                "turn": 2 if mode == "wrong_turn" else 1,
                "step": 0,
                "message": {"content": [{"type": "text", "text": "{}"}]},
                "interrupted": mode == "interrupted",
            },
        )
    with pytest.raises(CoreError):
        await DshSessionManager(FakeConnection([snapshot(), *records])).complete(intent, send=True)


async def test_accepted_then_disconnect_is_failure_without_retry(intent: PromptIntent) -> None:
    connection = FakeConnection([snapshot()])
    connection.disconnect = True
    with pytest.raises(CoreError):
        await DshSessionManager(connection).complete(intent, send=True)
    assert len(connection.calls) == 1 and connection.closed


async def test_timeout_never_reposts_or_cancels_model(intent: PromptIntent) -> None:
    connection = FakeConnection([snapshot()])
    with pytest.raises(CoreError) as error:
        await DshSessionManager(connection).complete(intent, send=True, timeout=0.01)
    assert error.value.code == ErrorCode.DSH_SESSION_TIMEOUT
    assert [item[0] for item in connection.calls] == ["session/prompt"]
    assert connection.closed


async def test_external_task_cancellation_propagates(intent: PromptIntent) -> None:
    connection = FakeConnection([snapshot()])
    task = asyncio.create_task(DshSessionManager(connection).complete(intent, send=False))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert connection.closed and connection.calls == []


async def test_create_workspace_session_and_explicit_cancel() -> None:
    connection = FakeConnection([])
    connection.results = {
        "workspace/create": {"workspace": {"workspaceId": "workspace-1"}},
        "session/create": {"sessionId": "session-chosen"},
    }
    manager = DshSessionManager(connection)
    assert await manager.create_workspace("E:/synthetic", rpc_id="workspace-rpc") == "workspace-1"
    assert (
        await manager.create_session(
            "workspace-1", "v3-research", session_id="session-chosen", rpc_id="session-rpc"
        )
        == "session-chosen"
    )
    await manager.cancel("session-chosen", rpc_id="cancel-rpc")
    assert connection.calls == [
        ("workspace/create", {"path": "E:/synthetic"}, "workspace-rpc"),
        (
            "session/create",
            {
                "workspaceId": "workspace-1",
                "agentPreset": "v3-research",
                "sessionId": "session-chosen",
            },
            "session-rpc",
        ),
        ("session/cancel", {"sessionId": "session-chosen"}, "cancel-rpc"),
    ]


@pytest.mark.parametrize("bad", ["future", "negative", "boolean", "missing_seq", "invalid_more"])
async def test_malformed_snapshot_rejected_before_model_call(
    intent: PromptIntent, bad: str
) -> None:
    frame = snapshot(turn(), 4)
    if bad == "future":
        frame["cursor"] = 2
    elif bad == "negative":
        frame["cursor"] = -2
    elif bad == "boolean":
        frame["cursor"] = True
    elif bad == "invalid_more":
        frame["hasMore"] = "false"
    else:
        frame["records"] = [{"type": "event", "event": {"type": "x", "data": {}}}]
    connection = FakeConnection([frame])
    with pytest.raises(CoreError):
        await DshSessionManager(connection).complete(intent, send=True, timeout=0.01)
    assert connection.calls == []


async def test_empty_new_session_cursor_is_minus_one(intent: PromptIntent) -> None:
    connection = FakeConnection([snapshot(cursor=-1), *turn(start=0)])
    result = await DshSessionManager(connection).complete(intent, send=True)
    assert result.baseline == -1 and result.user_seq == 1


async def test_duplicate_live_event_is_deduplicated(intent: PromptIntent) -> None:
    records = turn()
    result = await DshSessionManager(
        FakeConnection(
            [
                snapshot(),
                records[0],
                records[1],
                records[1],
                *records[2:],
            ]
        )
    ).complete(intent, send=True)
    assert len(result.events) == 4


async def test_resume_respects_saved_baseline() -> None:
    intent = PromptIntent("session-1", "request-1", "合成", "stream-1", baseline=4)
    connection = FakeConnection([snapshot(turn(), 4)])
    with pytest.raises(CoreError) as error:
        await DshSessionManager(connection).complete(intent, send=False, timeout=0.01)
    assert error.value.code == ErrorCode.DSH_SESSION_TIMEOUT
    assert connection.calls == []


@pytest.mark.parametrize("method", ["session/prompt", "session/cancel"])
async def test_not_accepted_is_failure(intent: PromptIntent, method: str) -> None:
    connection = FakeConnection([snapshot()])
    connection.results[method] = {"accepted": False}
    manager = DshSessionManager(connection)
    with pytest.raises(CoreError):
        if method == "session/prompt":
            await manager.complete(intent, send=True)
        else:
            await manager.cancel("session-1")
    assert len(connection.calls) == 1
