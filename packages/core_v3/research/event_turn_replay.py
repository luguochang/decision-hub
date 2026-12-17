"""原始逻辑 RPC/follow 原件与高层 outcome 交叉重建；无 live 参数。"""

import base64
import sqlite3
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass, field

from packages.core_v3.errors import CoreError
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.cassette_storage import Exchange
from packages.core_v3.research.dsh_events import DshTurnResult
from packages.core_v3.research.dsh_outcomes import ReplayDshSession
from packages.core_v3.research.dsh_protocol import DshStream
from packages.core_v3.research.dsh_recording import ReplayDshConnection
from packages.core_v3.research.dsh_session import DshSessionManager
from packages.core_v3.research.dsh_wire import decode_object
from packages.core_v3.research.model_turn_models import ModelTurnExecution, invalid
from packages.core_v3.research.state_machine import JsonValue


def raw_channels(store: CassetteStore, execution: ModelTurnExecution) -> dict[str, list[Exchange]]:
    prefix = execution.cassette_id + ":dsh-"
    with closing(sqlite3.connect(store.db_path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            "SELECT cassette_id,sequence FROM cassettes WHERE substr(cassette_id,1,?)=? "
            "ORDER BY cassette_id,sequence",
            (len(prefix), prefix),
        ).fetchall()
    channels: dict[str, list[Exchange]] = {}
    for key, sequence in rows:
        if key == execution.cassette_id + ":dsh-outcomes":
            continue
        entries = channels.setdefault(key, [])
        if type(sequence) is not int or sequence != len(entries):
            raise invalid("event_raw_channel_sequence_invalid")
        item = store.load(key, sequence)
        decode_object(base64.b64decode(item.request.body_b64, validate=True))
        if item.response is None or item.response.status != 200 or item.error is not None:
            raise invalid("event_raw_channel_envelope_invalid")
        decode_object(base64.b64decode(item.response.body_b64, validate=True))
        entries.append(item)
    return channels


class CountingStream:
    def __init__(self, stream: DshStream, counts: list[int]) -> None:
        self.stream, self.counts = stream, counts

    async def recv(self) -> dict[str, JsonValue]:
        self.counts[0] += 1
        return await self.stream.recv()


@dataclass
class CountingReplay:
    replay: ReplayDshConnection
    rpc_count: int = 0
    follow_counts: list[list[int]] = field(default_factory=lambda: list[list[int]]())

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        self.rpc_count += 1
        return await self.replay.rpc(method, request, rpc_id)

    @asynccontextmanager
    async def follow(self, session_id: str, stream_id: str) -> AsyncGenerator[DshStream]:
        counts = [1]
        self.follow_counts.append(counts)
        try:
            async with self.replay.follow(session_id, stream_id) as stream:
                yield CountingStream(stream, counts)
        finally:
            counts[0] += 1


async def native_result(
    store: CassetteStore,
    execution: ModelTurnExecution,
    channels: dict[str, list[Exchange]],
) -> DshTurnResult:
    connection = CountingReplay(ReplayDshConnection(store, execution.cassette_id))
    manager = DshSessionManager(connection)
    key = execution.cassette_id + ":dsh-rpc"
    if execution.mode == "send":
        calls = channels.get(key, [])
        if len(calls) < 3:
            raise invalid("event_native_creation_originals_missing")
        first = decode_object(base64.b64decode(calls[0].request.body_b64, validate=True))
        second = decode_object(base64.b64decode(calls[1].request.body_b64, validate=True))
        first_id, second_id = first.get("rpc_id"), second.get("rpc_id")
        if not isinstance(first_id, str) or not isinstance(second_id, str):
            raise invalid("event_native_creation_rpc_id_invalid")
        workspace = await manager.create_workspace(execution.workspace_path, rpc_id=first_id)
        await manager.create_session(
            workspace,
            execution.preset,
            session_id=execution.intent.session_id,
            rpc_id=second_id,
        )
    result = await manager.complete(execution.intent, send=execution.send)
    counts = {key: connection.rpc_count} if connection.rpc_count else {}
    counts.update(
        {
            f"{execution.cassette_id}:dsh-follow:{i}": item[0]
            for i, item in enumerate(connection.follow_counts)
        }
    )
    if counts != {name: len(items) for name, items in channels.items()}:
        raise invalid("event_native_transcript_not_fully_consumed")
    return result


async def replay_segments(
    cassettes: CassetteStore,
    segments: tuple[ModelTurnExecution, ...],
) -> DshTurnResult:
    successes: list[tuple[ModelTurnExecution, DshTurnResult]] = []
    for i, execution in enumerate(segments):
        channels = raw_channels(cassettes, execution)
        try:
            outcome = await ReplayDshSession(cassettes, execution.cassette_id).complete(
                execution.intent, send=execution.send
            )
        except CoreError:
            if i == len(segments) - 1 or execution.turn_recorded:
                raise
            continue
        if execution.mode == "replay":
            source = next(
                (
                    r
                    for e, r in reversed(successes)
                    if e.intent == execution.intent and e.send == execution.send
                ),
                None,
            )
            if channels or source != outcome:
                raise invalid("event_replay_source_original_mismatch")
        elif await native_result(cassettes, execution, channels) != outcome:
            raise invalid("event_native_outcome_mismatch")
        successes.append((execution, outcome))
    if not successes or successes[-1][0] != segments[-1]:
        raise invalid("event_turn_success_missing")
    return successes[-1][1]
