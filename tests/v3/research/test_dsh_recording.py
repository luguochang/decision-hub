"""逻辑 DSH 交互在独立 cassette 通道持久化后可严格离线重放。"""

import asyncio
import sqlite3
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, closing
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.dsh_protocol import DshStream
from packages.core_v3.research.dsh_recording import RecordingDshConnection, ReplayDshConnection
from packages.core_v3.research.state_machine import JsonValue


class SyntheticStream:
    def __init__(self, *, fail: bool = False) -> None:
        self.sequence = 0
        self.fail = fail

    async def recv(self) -> dict[str, JsonValue]:
        self.sequence += 1
        if self.fail:
            raise CoreError(ErrorCode.DSH_SESSION_CANCELLED, "Authorization=synthetic-secret")
        if self.sequence == 1:
            return {"type": "snapshot", "cursor": 10}
        return {"type": "event", "event": {"type": "turn/end", "seq": 11}}


class SyntheticConnection:
    def __init__(self, *, fail: bool = False, fail_open: bool = False) -> None:
        self.fail = fail
        self.fail_open = fail_open
        self.closed = False

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        if self.fail:
            raise CoreError(
                ErrorCode.DSH_SESSION_TIMEOUT, "Cookie=synthetic-secret", token="secret"
            )
        return {"method": method, "request": request, "rpc_id": rpc_id}

    @asynccontextmanager
    async def follow(self, session_id: str, stream_id: str) -> AsyncGenerator[DshStream]:
        if self.fail_open:
            raise CoreError(ErrorCode.DSH_SESSION_TIMEOUT, "token=synthetic-secret")
        try:
            yield SyntheticStream(fail=self.fail)
        finally:
            self.closed = True


def store_at(tmp_path: Path) -> CassetteStore:
    return CassetteStore(tmp_path / "recording.sqlite3", tmp_path / "originals")


async def interaction(connection: RecordingDshConnection | ReplayDshConnection) -> list[JsonValue]:
    results: list[JsonValue] = []
    async with connection.follow("session-1", "stream-1") as stream:
        results.append(await stream.recv())
        results.append(await connection.rpc("session/prompt", {"requestId": "request-1"}, "rpc-1"))
        results.append(await stream.recv())
    return results


def test_separate_rpc_and_follow_channels_replay_after_reopening(tmp_path: Path) -> None:
    underlying = SyntheticConnection()
    recorded = asyncio.run(
        interaction(RecordingDshConnection(store_at(tmp_path), "run-1", underlying))
    )
    replayed = asyncio.run(interaction(ReplayDshConnection(store_at(tmp_path), "run-1")))
    assert recorded == replayed
    assert underlying.closed
    with closing(sqlite3.connect(tmp_path / "recording.sqlite3")) as connection:
        rows = connection.execute(
            "SELECT cassette_id, COUNT(*) FROM cassettes GROUP BY cassette_id ORDER BY cassette_id"
        ).fetchall()
    assert len(rows) == 2
    assert sorted(row[1] for row in rows) == [1, 4]


def test_rpc_order_and_ids_are_strict_and_mismatch_does_not_consume(tmp_path: Path) -> None:
    async def scenario() -> None:
        recorder = RecordingDshConnection(store_at(tmp_path), "run-1", SyntheticConnection())
        expected = await recorder.rpc("session/create", {"workspaceId": "w"}, "rpc-1")
        replay = ReplayDshConnection(store_at(tmp_path), "run-1")
        cases: list[tuple[str, dict[str, JsonValue], str]] = [
            ("session/prompt", {"workspaceId": "w"}, "rpc-1"),
            ("session/create", {"workspaceId": "different"}, "rpc-1"),
            ("session/create", {"workspaceId": "w"}, "other-id"),
        ]
        for method, request, rpc_id in cases:
            with pytest.raises(CoreError) as caught:
                await replay.rpc(method, request, rpc_id)
            assert caught.value.code is ErrorCode.REPLAY_MISMATCH
        assert await replay.rpc("session/create", {"workspaceId": "w"}, "rpc-1") == expected
        with pytest.raises(CoreError) as caught:
            await replay.rpc("session/create", {"workspaceId": "w"}, "rpc-1")
        assert caught.value.code is ErrorCode.REPLAY_MISMATCH

    asyncio.run(scenario())


@pytest.mark.parametrize("session,stream", [("other", "stream-1"), ("session-1", "other")])
def test_follow_identity_is_strict(tmp_path: Path, session: str, stream: str) -> None:
    asyncio.run(
        interaction(RecordingDshConnection(store_at(tmp_path), "run-1", SyntheticConnection()))
    )

    async def scenario() -> None:
        replay = ReplayDshConnection(store_at(tmp_path), "run-1")
        with pytest.raises(CoreError) as caught:
            async with replay.follow(session, stream):
                pytest.fail("identity mismatch must not yield")
        assert caught.value.code is ErrorCode.REPLAY_MISMATCH

    asyncio.run(scenario())


def test_explicit_rpc_and_stream_failures_replay_without_secret_details(tmp_path: Path) -> None:
    async def scenario(connection: RecordingDshConnection | ReplayDshConnection) -> None:
        with pytest.raises(CoreError) as caught:
            await connection.rpc("session/prompt", {}, "rpc-1")
        assert caught.value.code is ErrorCode.DSH_SESSION_TIMEOUT
        async with connection.follow("session-1", "stream-1") as stream:
            with pytest.raises(CoreError) as caught:
                await stream.recv()
            assert caught.value.code is ErrorCode.DSH_SESSION_CANCELLED

    asyncio.run(
        scenario(
            RecordingDshConnection(store_at(tmp_path), "run-1", SyntheticConnection(fail=True))
        )
    )
    asyncio.run(scenario(ReplayDshConnection(store_at(tmp_path), "run-1")))
    for path in (tmp_path / "originals").glob("*.json"):
        assert b"synthetic-secret" not in path.read_bytes()
        assert b"Cookie" not in path.read_bytes()
        assert b"token" not in path.read_bytes()


def test_follow_open_failure_is_recorded(tmp_path: Path) -> None:
    async def scenario(connection: RecordingDshConnection | ReplayDshConnection) -> None:
        with pytest.raises(CoreError) as caught:
            async with connection.follow("session-1", "stream-1"):
                pytest.fail("failed open must not yield")
        assert caught.value.code is ErrorCode.DSH_SESSION_TIMEOUT

    recorder = RecordingDshConnection(
        store_at(tmp_path), "run-1", SyntheticConnection(fail_open=True)
    )
    asyncio.run(scenario(recorder))
    asyncio.run(scenario(ReplayDshConnection(store_at(tmp_path), "run-1")))


def test_replay_refuses_tampered_original_and_missing_cassette(tmp_path: Path) -> None:
    async def record() -> None:
        await RecordingDshConnection(store_at(tmp_path), "run-1", SyntheticConnection()).rpc(
            "session/create", {}, "rpc-1"
        )

    asyncio.run(record())
    original = next((tmp_path / "originals").glob("*.json"))
    original.write_bytes(original.read_bytes() + b" ")

    async def replay(cassette_id: str) -> None:
        with pytest.raises(CoreError) as caught:
            await ReplayDshConnection(store_at(tmp_path), cassette_id).rpc(
                "session/create", {}, "rpc-1"
            )
        expected = (
            ErrorCode.REPLAY_MISMATCH if cassette_id == "run-1" else ErrorCode.CASSETTE_NOT_FOUND
        )
        assert caught.value.code is expected

    asyncio.run(replay("run-1"))
    asyncio.run(replay("missing"))


def test_open_recording_failure_still_closes_underlying_observation(tmp_path: Path) -> None:
    class UnwritableStore(CassetteStore):
        def append(
            self,
            cassette_id: str,
            request: object,
            *,
            response: object = None,
            error: object = None,
        ) -> int:
            raise CoreError(ErrorCode.REPLAY_MISMATCH, "synthetic archive failure")

    underlying = SyntheticConnection()
    store = UnwritableStore(tmp_path / "db.sqlite3", tmp_path / "originals")

    async def scenario() -> None:
        with pytest.raises(CoreError) as caught:
            async with RecordingDshConnection(store, "run-1", underlying).follow("session-1", "s"):
                pytest.fail("unrecorded observation must not yield")
        assert caught.value.message == "synthetic archive failure"
        assert underlying.closed

    asyncio.run(scenario())
    assert underlying.closed


@pytest.mark.parametrize("record_follow", [False, True])
def test_reused_cassette_id_is_rejected_before_silently_appending(
    tmp_path: Path, record_follow: bool
) -> None:
    async def record() -> None:
        recorder = RecordingDshConnection(store_at(tmp_path), "run-1", SyntheticConnection())
        if record_follow:
            async with recorder.follow("session-1", "stream-1") as stream:
                await stream.recv()
        else:
            await recorder.rpc("session/create", {}, "rpc-1")

    asyncio.run(record())
    with pytest.raises(CoreError) as caught:
        RecordingDshConnection(store_at(tmp_path), "run-1", SyntheticConnection())
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH
    assert caught.value.context["reason"] == "cassette_id_reused"
    RecordingDshConnection(store_at(tmp_path), "run-2", SyntheticConnection())


def test_cancelled_recv_has_explicit_replay_marker_instead_of_order_mismatch(
    tmp_path: Path,
) -> None:
    class WaitingStream:
        async def recv(self) -> dict[str, JsonValue]:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

    class WaitingConnection(SyntheticConnection):
        @asynccontextmanager
        async def follow(self, session_id: str, stream_id: str) -> AsyncGenerator[DshStream]:
            yield WaitingStream()

    async def record() -> None:
        recorder = RecordingDshConnection(store_at(tmp_path), "run-1", WaitingConnection())
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.01), recorder.follow("session-1", "stream-1") as stream:
                await stream.recv()

    async def replay() -> None:
        async with ReplayDshConnection(store_at(tmp_path), "run-1").follow(
            "session-1", "stream-1"
        ) as stream:
            with pytest.raises(CoreError) as caught:
                await stream.recv()
            assert caught.value.code is ErrorCode.DSH_SESSION_CANCELLED
            assert caught.value.context["reason"] == "observation_cancelled"

    asyncio.run(record())
    asyncio.run(replay())
