"""复现隔离Host真实失败；fixture删除诊断原文并关联未修改原录制的哈希。"""

import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.dsh_outcomes import RecordingDshSession, ReplayDshSession
from packages.core_v3.research.dsh_protocol import DshStream
from packages.core_v3.research.dsh_session import DshSessionManager, PromptIntent
from packages.core_v3.research.state_machine import JsonValue


class RecordedFailure:
    def __init__(self, session_id: str, events: list[dict[str, JsonValue]]) -> None:
        self.session_id = session_id
        self.events = events

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        raise AssertionError("实际失败的离线恢复不应重发RPC。")

    @asynccontextmanager
    async def follow(self, session_id: str, stream_id: str) -> AsyncGenerator[DshStream]:
        assert session_id == self.session_id
        yield self

    async def recv(self) -> dict[str, JsonValue]:
        return {
            "type": "snapshot",
            "header": {"id": self.session_id},
            "cursor": max(cast(int, e["seq"]) for e in self.events),
            "hasMore": False,
            "records": [{"type": "event", "event": event} for event in self.events],
        }


async def test_real_missing_credential_failure_preserves_safe_cause_offline(
    cassette: CassetteStore,
) -> None:
    path = Path(__file__).resolve().parents[1] / "fixtures/dsh/missing_credential.json"
    fixture = cast(dict[str, JsonValue], json.loads(path.read_text(encoding="utf-8")))
    data = cast(dict[str, JsonValue], fixture["intent"])
    intent = PromptIntent(
        cast(str, data["session_id"]),
        cast(str, data["request_id"]),
        cast(str, data["text"]),
        cast(str, data["stream_id"]),
        baseline=cast(int, data["baseline"]),
    )
    events = cast(list[dict[str, JsonValue]], fixture["events"])
    assert len(cast(str, fixture["source_exchange_sha256"])) == 64
    manager = DshSessionManager(RecordedFailure(intent.session_id, events))
    with pytest.raises(CoreError) as original:
        await RecordingDshSession(manager, cassette, "real-missing-credential").complete(
            intent,
            send=False,
        )
    assert original.value.code is ErrorCode.STAGE_TRANSITION_INVALID
    assert original.value.context["provider_error_code"] == "MISSING_CREDENTIAL"
    with pytest.raises(CoreError) as replayed:
        await ReplayDshSession(cassette, "real-missing-credential").complete(intent, send=False)
    assert replayed.value.code is original.value.code
    assert replayed.value.context["provider_error_code"] == "MISSING_CREDENTIAL"
