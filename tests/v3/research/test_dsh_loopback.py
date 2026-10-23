"""真实本地 HTTP/WebSocket 契约集成；服务端内容明确合成，不调用模型。"""

import asyncio
import json
import socket
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import cast

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect
from uvicorn import Config, Server

from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.dsh_outcomes import RecordingDshSession, ReplayDshSession
from packages.core_v3.research.dsh_recording import RecordingDshConnection, ReplayDshConnection
from packages.core_v3.research.dsh_session import DshSessionManager, PromptIntent
from packages.core_v3.research.dsh_transport import NativeDshConnection
from packages.core_v3.research.state_machine import JsonValue


def as_object(value: JsonValue) -> dict[str, JsonValue]:
    assert isinstance(value, dict)
    return value


class SyntheticHost:
    def __init__(self) -> None:
        self.events: list[dict[str, JsonValue]] = []
        self.request_ids: list[str] = []
        self.queue: asyncio.Queue[dict[str, JsonValue]] = asyncio.Queue()
        self.app = Starlette(
            routes=[
                Route("/", self.login),
                Route("/api/{method:path}", self.rpc, methods=["POST"]),
                WebSocketRoute("/api/remote.mux", self.follow),
            ]
        )

    async def login(self, request: Request) -> Response:
        assert request.query_params["token"] == "synthetic-process-token"
        return RedirectResponse(
            "/",
            status_code=303,
            headers={
                "set-cookie": "synthetic_auth=synthetic-cookie; HttpOnly; SameSite=Strict; Path=/",
            },
        )

    async def rpc(self, request: Request) -> Response:
        assert request.cookies["synthetic_auth"] == "synthetic-cookie"
        body = cast(dict[str, JsonValue], await request.json())
        method = cast(str, request.path_params["method"])
        assert body["type"] == "client-request" and body["method"] == method
        data = as_object(as_object(as_object(body["payload"])["args"])["request"])
        if method == "workspace/create":
            value: dict[str, JsonValue] = {"workspace": {"workspaceId": "synthetic-workspace"}}
        elif method == "session/create":
            assert data["workspaceId"] == "synthetic-workspace"
            value = {"sessionId": "synthetic-session"}
        elif method == "session/prompt":
            await self.prompt(data)
            value = {"accepted": True}
        elif method == "session/cancel":
            value = {"accepted": True}
        else:
            raise AssertionError(f"本地集成未预期的方法：{method}")
        return JSONResponse(
            {
                "type": "server-response",
                "rpcId": body["rpcId"],
                "result": {"ok": True, "value": value},
            }
        )

    async def prompt(self, request: dict[str, JsonValue]) -> None:
        assert request["sessionId"] == "synthetic-session" and request["mode"] == "queue"
        request_id = cast(str, request["requestId"])
        self.request_ids.append(request_id)
        turn = len(self.request_ids)
        content = json.dumps({"synthetic": True, "context_requests": self.request_ids})
        entries: list[tuple[str, dict[str, JsonValue]]] = [
            ("turn/start", {"turn": turn}),
            (
                "user/message",
                {"source": {"kind": "user", "rpcId": request_id}, "content": request["content"]},
            ),
            (
                "assistant/message",
                {
                    "turn": turn,
                    "step": 0,
                    "message": {"content": [{"type": "text", "text": content}]},
                },
            ),
            ("turn/end", {"turn": turn, "reason": {"kind": "completed"}}),
        ]
        for event_type, data in entries:
            event: dict[str, JsonValue] = {
                "type": event_type,
                "seq": len(self.events),
                "time": 0,
                "data": data,
            }
            self.events.append(event)
            await self.queue.put({"type": "event", "event": event})

    async def follow(self, socket: WebSocket) -> None:
        assert socket.cookies["synthetic_auth"] == "synthetic-cookie"
        await socket.accept()
        opening = cast(dict[str, JsonValue], await socket.receive_json())
        assert opening["type"] == "open" and opening["endpoint"] == "session/follow"
        stream_id = opening["streamId"]
        snapshot: dict[str, JsonValue] = {
            "type": "snapshot",
            "header": {"id": "synthetic-session"},
            "cursor": len(self.events) - 1,
            "hasMore": False,
            "records": [{"type": "event", "event": event} for event in self.events],
        }
        await socket.send_json({"type": "item", "streamId": stream_id, "value": snapshot})
        receiver = asyncio.create_task(socket.receive_json())
        try:
            while not receiver.done():
                next_event = asyncio.create_task(self.queue.get())
                done, _ = await asyncio.wait(
                    [receiver, next_event], return_when=asyncio.FIRST_COMPLETED
                )
                if next_event in done:
                    await socket.send_json(
                        {"type": "item", "streamId": stream_id, "value": next_event.result()}
                    )
                else:
                    next_event.cancel()
                    await asyncio.gather(next_event, return_exceptions=True)
        except WebSocketDisconnect:
            pass
        finally:
            receiver.cancel()
            await asyncio.gather(receiver, return_exceptions=True)


@asynccontextmanager
async def loopback_host() -> AsyncGenerator[tuple[str, SyntheticHost]]:
    host = SyntheticHost()
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    address = listener.getsockname()
    server = Server(Config(host.app, log_config=None, log_level="error", lifespan="off"))
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(5):
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.001)
        yield f"http://127.0.0.1:{address[1]}", host
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 5)
        listener.close()


async def test_real_loopback_two_turns_then_reopen_and_replay_offline(
    cassette: CassetteStore, tmp_path: Path
) -> None:
    intents = [
        PromptIntent(
            "synthetic-session",
            f"synthetic-request-{number}",
            "合成本地协议测试",
            f"synthetic-follow-{number}",
        )
        for number in (1, 2)
    ]
    async with loopback_host() as (origin, host):
        native = NativeDshConnection(origin)
        try:
            await native.authenticate(origin + "/?token=synthetic-process-token")
            manager = DshSessionManager(RecordingDshConnection(cassette, "synthetic-wire", native))
            workspace = await manager.create_workspace(str(tmp_path), rpc_id="synthetic-workspace")
            session = await manager.create_session(
                workspace, "decision-hub-v3", rpc_id="synthetic-create"
            )
            assert session == "synthetic-session"
            outcomes = RecordingDshSession(manager, cassette, "synthetic-wire")
            results = [await outcomes.complete(intent, send=True, timeout=5) for intent in intents]
            assert host.request_ids == [intent.request_id for intent in intents]
            assert results[0].output["context_requests"] == [intents[0].request_id]
            assert results[1].output["context_requests"] == host.request_ids
            assert results[0].turn < results[1].turn
            assert all(r.user_seq < r.assistant_seq < r.end_seq for r in results)
        finally:
            await native.aclose()
    reopened = CassetteStore(cassette.db_path, cassette.directory)
    offline = DshSessionManager(ReplayDshConnection(reopened, "synthetic-wire"))
    workspace = await offline.create_workspace(str(tmp_path), rpc_id="synthetic-workspace")
    assert (
        await offline.create_session(workspace, "decision-hub-v3", rpc_id="synthetic-create")
        == session
    )
    assert [await offline.complete(intent, send=True, timeout=5) for intent in intents] == results
    semantic_replay = ReplayDshSession(reopened, "synthetic-wire")
    assert [await semantic_replay.complete(intent, send=True) for intent in intents] == results
    originals = "".join(
        path.read_text(encoding="utf-8") for path in cassette.directory.glob("*.json")
    )
    assert "synthetic-process-token" not in originals and "synthetic-cookie" not in originals
