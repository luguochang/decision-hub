"""原生 DSH 会话管理；恢复仅观察既有请求，绝不自动重发模型调用。"""

import asyncio
from dataclasses import dataclass
from uuid import uuid4

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.dsh_events import (
    DshTurnResult,
    EventJournal,
    history_records,
    integer,
    invalid,
    object_value,
    record_seq,
)
from packages.core_v3.research.dsh_protocol import DshConnection, DshStream
from packages.core_v3.research.state_machine import JsonValue


@dataclass(frozen=True)
class PromptIntent:
    """调用 complete 前由调用方持久化；prepared 意图恢复必须使用 send=False。"""

    session_id: str
    request_id: str
    text: str
    stream_id: str
    baseline: int = -1

    def __post_init__(self) -> None:
        if not all(
            value.strip() for value in (self.session_id, self.request_id, self.text, self.stream_id)
        ):
            raise ValueError("会话、请求、文本与流标识不能为空")
        integer(self.baseline, minimum=-1)


class DshSessionManager:
    def __init__(self, connection: DshConnection) -> None:
        self.connection = connection

    async def create_workspace(self, path: str, *, rpc_id: str | None = None) -> str:
        value = await self.connection.rpc(
            "workspace/create", {"path": path}, rpc_id or str(uuid4())
        )
        result = object_value(value.get("workspace")).get("workspaceId")
        return self._identifier(result)

    async def create_session(
        self,
        workspace_id: str,
        preset: str,
        *,
        session_id: str | None = None,
        rpc_id: str | None = None,
    ) -> str:
        request: dict[str, JsonValue] = {"workspaceId": workspace_id, "agentPreset": preset}
        if session_id is not None:
            request["sessionId"] = session_id
        value = await self.connection.rpc("session/create", request, rpc_id or str(uuid4()))
        result = self._identifier(value.get("sessionId"))
        if session_id is not None and result != session_id:
            raise invalid("session_id_mismatch")
        return result

    async def cancel(self, session_id: str, *, rpc_id: str | None = None) -> None:
        value = await self.connection.rpc(
            "session/cancel", {"sessionId": session_id}, rpc_id or str(uuid4())
        )
        self._accepted(value)

    async def complete(
        self,
        intent: PromptIntent,
        *,
        send: bool,
        timeout: float = 900,
    ) -> DshTurnResult:
        """超时只结束观察，保留可恢复会话；明确取消由 cancel 单独发起。"""
        try:
            async with asyncio.timeout(timeout):
                async with self.connection.follow(intent.session_id, intent.stream_id) as stream:
                    return await self._observe(intent, stream, send)
        except TimeoutError as error:
            raise CoreError(
                ErrorCode.DSH_SESSION_TIMEOUT,
                "DSH 会话等待超时",
                request_id=intent.request_id,
                session_id=intent.session_id,
            ) from error
        except (EOFError, OSError) as error:
            raise invalid("stream_disconnected_before_proof") from error

    async def _observe(self, intent: PromptIntent, stream: DshStream, send: bool) -> DshTurnResult:
        opening = await stream.recv()
        if opening.get("type") != "snapshot":
            raise invalid("missing_opening_snapshot")
        if object_value(opening.get("header")).get("id") != intent.session_id:
            raise invalid("snapshot_session_mismatch")
        cursor = integer(opening.get("cursor"), minimum=-1)
        if cursor < intent.baseline:
            raise invalid("session_cursor_regressed")
        records = history_records(opening.get("records"))
        if not isinstance(opening.get("hasMore"), bool):
            raise invalid("invalid_history_has_more")
        if any(record_seq(record) > cursor for record in records):
            raise invalid("history_past_observed_cursor")
        journal = EventJournal()
        journal.add(records)
        baseline = cursor if send else intent.baseline
        if send:
            accepted = await self.connection.rpc(
                "session/prompt",
                {
                    "requestId": intent.request_id,
                    "sessionId": intent.session_id,
                    "mode": "queue",
                    "content": [{"type": "text", "text": intent.text}],
                    "clientTimeZone": "Asia/Shanghai",
                },
                intent.request_id,
            )
            self._accepted(accepted)
        else:
            await self._restore(intent, opening, cursor, records, journal)
        while True:
            result = journal.completed(intent.session_id, intent.request_id, baseline)
            if result is not None:
                return result
            frame = await stream.recv()
            if frame.get("type") != "event":
                raise invalid("unexpected_follow_frame")
            journal.add([frame])

    async def _restore(
        self,
        intent: PromptIntent,
        opening: dict[str, JsonValue],
        cursor: int,
        records: list[dict[str, JsonValue]],
        journal: EventJournal,
    ) -> None:
        more = opening.get("hasMore")
        if not isinstance(more, bool):
            raise invalid("invalid_history_has_more")
        before = min((record_seq(record) for record in records), default=cursor + 1)
        while more and before > intent.baseline:
            page = await self.connection.rpc(
                "session/page",
                {
                    "address": {"kind": "session", "sessionId": intent.session_id},
                    "throughSeq": cursor,
                    "beforeSeq": before,
                    "maxMessages": 10,
                },
                f"{intent.request_id}:page:{before}",
            )
            records = history_records(page.get("records"))
            more = page.get("hasMore")
            if not isinstance(more, bool) or not records:
                raise invalid("history_pagination_did_not_progress")
            next_before = min(record_seq(record) for record in records)
            if next_before >= before or any(record_seq(record) >= before for record in records):
                raise invalid("history_pagination_did_not_progress")
            journal.add(records)
            before = next_before

    @staticmethod
    def _identifier(value: JsonValue) -> str:
        if not isinstance(value, str) or not value.strip():
            raise invalid("invalid_created_identifier")
        return value

    @staticmethod
    def _accepted(value: dict[str, JsonValue]) -> None:
        if value.get("accepted") is not True:
            raise invalid("rpc_not_accepted")
