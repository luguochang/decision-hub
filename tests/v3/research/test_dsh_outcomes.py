"""高层失败结果必须可立即离线重放，不依赖网络等待或原墙钟时长。"""

import asyncio
import base64
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import asdict, replace

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.cassette_storage import ResponseData
from packages.core_v3.research.dsh_events import DshTurnResult
from packages.core_v3.research.dsh_outcomes import (
    RecordingDshSession,
    ReplayDshSession,
    outcome_request,
)
from packages.core_v3.research.dsh_protocol import DshStream
from packages.core_v3.research.dsh_session import DshSessionManager, PromptIntent
from packages.core_v3.research.state_machine import JsonValue

INTENT = PromptIntent("synthetic-session", "synthetic-request", "合成等待", "synthetic-stream")


class WaitingConnection:
    def __init__(self) -> None:
        self.waiting = asyncio.Event()
        self.first = True

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        raise AssertionError("恢复观察不得重发RPC。")

    @asynccontextmanager
    async def follow(self, session_id: str, stream_id: str) -> AsyncGenerator[DshStream]:
        yield self

    async def recv(self) -> dict[str, JsonValue]:
        if self.first:
            self.first = False
            return {
                "type": "snapshot",
                "header": {"id": INTENT.session_id},
                "cursor": -1,
                "records": [],
                "hasMore": False,
            }
        self.waiting.set()
        await asyncio.Future[None]()
        raise AssertionError("等待不应自行完成。")


async def test_outer_session_deadline_is_recorded_and_replays_without_waiting(
    cassette: CassetteStore,
) -> None:
    manager = DshSessionManager(WaitingConnection())
    recorded = RecordingDshSession(manager, cassette, "synthetic-outcome")
    with pytest.raises(CoreError) as live:
        await recorded.complete(INTENT, send=False, timeout=0.01)
    assert live.value.code is ErrorCode.DSH_SESSION_TIMEOUT
    reopened = CassetteStore(cassette.db_path, cassette.directory)
    async with asyncio.timeout(1):
        with pytest.raises(CoreError) as replayed:
            await ReplayDshSession(reopened, "synthetic-outcome").complete(
                INTENT,
                send=False,
                timeout=900,
            )
    assert replayed.value.code is live.value.code


async def test_external_task_cancellation_remains_cancellation_offline(
    cassette: CassetteStore,
) -> None:
    connection = WaitingConnection()
    recorded = RecordingDshSession(DshSessionManager(connection), cassette, "synthetic-cancel")
    task = asyncio.create_task(recorded.complete(INTENT, send=False))
    await asyncio.wait_for(connection.waiting.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with pytest.raises(asyncio.CancelledError):
        await ReplayDshSession(cassette, "synthetic-cancel").complete(INTENT, send=False)


class CompletedSession:
    async def complete(
        self, intent: PromptIntent, *, send: bool, timeout: float = 900
    ) -> DshTurnResult:
        events: tuple[dict[str, JsonValue], ...] = (
            {"type": "turn/start", "seq": 0, "data": {"turn": 1}},
            {
                "type": "user/message",
                "seq": 1,
                "data": {"source": {"kind": "user", "rpcId": intent.request_id}},
            },
            {
                "type": "assistant/message",
                "seq": 2,
                "data": {
                    "turn": 1,
                    "step": 0,
                    "message": {"content": [{"type": "text", "text": '{"synthetic":true}'}]},
                },
            },
            {"type": "turn/end", "seq": 3, "data": {"turn": 1, "reason": {"kind": "completed"}}},
        )
        return DshTurnResult(
            intent.session_id,
            intent.request_id,
            1,
            -1,
            1,
            2,
            3,
            '{"synthetic":true}',
            {"synthetic": True},
            events,
            (),
        )


async def test_outcome_reopens_success_and_strictly_matches_intent(cassette: CassetteStore) -> None:
    expected = await RecordingDshSession(
        CompletedSession(), cassette, "synthetic-success"
    ).complete(
        INTENT,
        send=True,
    )
    replay = ReplayDshSession(
        CassetteStore(cassette.db_path, cassette.directory), "synthetic-success"
    )
    changed = PromptIntent(INTENT.session_id, "different-request", INTENT.text, INTENT.stream_id)
    with pytest.raises(CoreError) as mismatch:
        await replay.complete(changed, send=True)
    assert mismatch.value.code is ErrorCode.REPLAY_MISMATCH
    assert await replay.complete(INTENT, send=True) == expected


class FailedSession:
    async def complete(
        self, intent: PromptIntent, *, send: bool, timeout: float = 900
    ) -> DshTurnResult:
        raise CoreError(
            ErrorCode.EVIDENCE_INSUFFICIENT, "synthetic-secret", token="synthetic-secret"
        )


async def test_failure_outcome_omits_arbitrary_exception_secrets(cassette: CassetteStore) -> None:
    with pytest.raises(CoreError):
        await RecordingDshSession(FailedSession(), cassette, "synthetic-secret-case").complete(
            INTENT,
            send=True,
        )
    exchange = cassette.load("synthetic-secret-case:dsh-outcomes", 0)
    assert exchange.response is not None
    assert "synthetic-secret" not in base64.b64decode(exchange.response.body_b64).decode("utf-8")
    with pytest.raises(CoreError) as replayed:
        await ReplayDshSession(cassette, "synthetic-secret-case").complete(INTENT, send=True)
    assert replayed.value.code is ErrorCode.EVIDENCE_INSUFFICIENT
    assert "synthetic-secret" not in str(replayed.value.as_log_fields())


async def test_invalid_outcome_payload_fails_instead_of_falling_back(
    cassette: CassetteStore,
) -> None:
    await RecordingDshSession(CompletedSession(), cassette, "synthetic-bad").complete(
        INTENT, send=True
    )
    originals = list(cassette.directory.glob("*.json"))
    assert len(originals) == 1
    original = originals[0]
    original.write_bytes(b"synthetic corrupted original")
    with pytest.raises(CoreError) as caught:
        await ReplayDshSession(cassette, "synthetic-bad").complete(INTENT, send=True)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH


class InvalidSession:
    def __init__(self, result: DshTurnResult) -> None:
        self.result = result

    async def complete(
        self, intent: PromptIntent, *, send: bool, timeout: float = 900
    ) -> DshTurnResult:
        return self.result


@pytest.mark.parametrize(
    "change",
    [
        {"session_id": "another-session"},
        {"request_id": "another-request"},
        {"user_seq": 2},
        {"output": {"synthetic": False}},
        {"output": {"synthetic": 1}},
        {"text": "{}"},
        {"events": ()},
        {"turn": True},
    ],
)
@pytest.mark.parametrize("mode", ["record", "replay"])
async def test_semantically_invalid_success_never_returns_as_completed(
    cassette: CassetteStore,
    change: dict[str, object],
    mode: str,
) -> None:
    valid = await CompletedSession().complete(INTENT, send=True)
    invalid = replace(valid, **change)
    if mode == "record":
        completer = RecordingDshSession(InvalidSession(invalid), cassette, "invalid-proof")
        with pytest.raises(CoreError):
            await completer.complete(INTENT, send=True)
    else:
        raw = json.dumps({"kind": "success", "result": asdict(invalid)}).encode("utf-8")
        cassette.append(
            "invalid-proof:dsh-outcomes",
            outcome_request(INTENT, True),
            response=ResponseData(
                status=200, headers=(), body_b64=base64.b64encode(raw).decode("ascii")
            ),
        )
        with pytest.raises(CoreError) as caught:
            await ReplayDshSession(cassette, "invalid-proof").complete(INTENT, send=True)
        assert caught.value.code is ErrorCode.REPLAY_MISMATCH


@pytest.mark.parametrize("mode", ["record", "replay"])
async def test_resume_outcome_cannot_raise_persisted_baseline(
    cassette: CassetteStore,
    mode: str,
) -> None:
    valid = await CompletedSession().complete(INTENT, send=False)
    invalid = replace(valid, baseline=0)
    if mode == "record":
        with pytest.raises(CoreError):
            await RecordingDshSession(
                InvalidSession(invalid), cassette, "raised-baseline"
            ).complete(
                INTENT,
                send=False,
            )
    else:
        raw = json.dumps({"kind": "success", "result": asdict(invalid)}).encode("utf-8")
        cassette.append(
            "raised-baseline:dsh-outcomes",
            outcome_request(INTENT, False),
            response=ResponseData(
                status=200, headers=(), body_b64=base64.b64encode(raw).decode("ascii")
            ),
        )
        with pytest.raises(CoreError) as caught:
            await ReplayDshSession(cassette, "raised-baseline").complete(INTENT, send=False)
        assert caught.value.code is ErrorCode.REPLAY_MISMATCH
