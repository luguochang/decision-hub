"""真实临时存储与合成原生 DSH 验证证据阶段；不访问模型或网络。"""

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.dsh_protocol import DshStream
from packages.core_v3.research.dsh_session import DshSessionManager
from packages.core_v3.research.evidence_models import EvidenceBundle
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.stage_evidence import EvidenceStage
from packages.core_v3.research.stage_prepare import PrepareStage
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchStore


def output() -> dict[str, JsonValue]:
    return {
        "items": [
            {
                "role": "key" if index < 3 else "counter",
                "claim": f"合成观点{index}",
                "quote": word,
                "source_id": f"synthetic:{index % 3}",
            }
            for index, word in enumerate(("alpha", "beta", "gamma", "delta"))
        ]
    }


class NativeConnection:
    def __init__(self) -> None:
        self.history: list[dict[str, JsonValue]] = []
        self.calls: list[str] = []
        self.session_id = ""
        self.response = output()
        self.fail_create = False
        self.fail_prompt = False
        self.cancel_prompt = False
        self.observer: ResearchStore | None = None
        self.offline = False
        self.pending: str | None = None

    def emit(self, request_id: str) -> None:
        start = len(self.history)
        turn = start // 4 + 1
        records: list[tuple[str, dict[str, JsonValue]]] = [
            ("turn/start", {"turn": turn}),
            ("user/message", {"source": {"kind": "user", "rpcId": request_id}}),
            (
                "assistant/message",
                {
                    "turn": turn,
                    "step": 0,
                    "message": {"content": [{"type": "text", "text": json.dumps(self.response)}]},
                },
            ),
            ("turn/end", {"turn": turn, "reason": {"kind": "completed"}}),
        ]
        self.history.extend(
            {
                "type": "event",
                "event": {"type": kind, "seq": start + offset, "time": 0, "data": data},
            }
            for offset, (kind, data) in enumerate(records)
        )

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        assert not self.offline, "离线恢复不得调用真实连接"
        self.calls.append(method)
        if method == "workspace/create":
            return {"workspace": {"workspaceId": "synthetic-workspace"}}
        if method == "session/create":
            self.session_id = cast(str, request["sessionId"])
            if self.fail_create:
                raise CoreError(ErrorCode.DSH_SESSION_TIMEOUT, "合成创建受理未知")
            return {"sessionId": self.session_id}
        if method == "session/prompt":
            self.pending = cast(str, request["requestId"])
            assert self.observer is not None
            saved = self.observer.get_run("r1")
            assert saved is not None
            execution = saved.checkpoint["evidence_execution"]
            assert isinstance(execution, dict)
            intent = execution["intent"]
            assert isinstance(intent, dict) and intent["request_id"] == self.pending
            if self.cancel_prompt:
                raise asyncio.CancelledError
            if self.fail_prompt:
                raise CoreError(ErrorCode.DSH_SESSION_TIMEOUT, "合成请求受理未知")
            self.emit(self.pending)
            return {"accepted": True}
        raise AssertionError(method)

    @asynccontextmanager
    async def follow(self, session_id: str, stream_id: str) -> AsyncGenerator[DshStream]:
        assert not self.offline, "离线恢复不得打开会话"
        self.calls.append("follow")
        yield NativeStream(self, session_id)


class NativeStream:
    def __init__(self, connection: NativeConnection, session_id: str) -> None:
        self.connection, self.session_id = connection, session_id
        self.index = len(connection.history)
        self.opened = False

    async def recv(self) -> dict[str, JsonValue]:
        if not self.opened:
            self.opened = True
            return {
                "type": "snapshot",
                "header": {"id": self.session_id},
                "cursor": self.index - 1,
                "records": list(self.connection.history),
                "hasMore": False,
            }
        if self.index >= len(self.connection.history):
            raise EOFError("合成流没有完整结果")
        result = self.connection.history[self.index]
        self.index += 1
        return result


@dataclass
class EvidenceEnvironment:
    store: ResearchStore
    features: FeatureStore
    artifacts: ArtifactStore
    logs: SessionLogStore
    cassette: CassetteStore
    connection: NativeConnection
    stage: EvidenceStage
    runner: ResearchRunner


@pytest.fixture
def environment(
    research_store: ResearchStore,
    feature_store: FeatureStore,
    cassette: CassetteStore,
    db_path: Path,
    tmp_path: Path,
    as_of: datetime,
) -> EvidenceEnvironment:
    feature_store.write_features(
        [
            Feature(
                kind,
                "BTC-USDT-PERP",
                as_of - timedelta(seconds=1),
                {"text": "alpha beta gamma delta", "close": "123.4500", "synthetic": True},
                f"synthetic:{index}",
            )
            for index, kind in enumerate(("kline_1m", "funding_rate", "oi"))
        ]
    )
    research_store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    artifacts = ArtifactStore(db_path, tmp_path / "originals")
    logs = SessionLogStore(db_path)
    connection = NativeConnection()
    connection.observer = ResearchStore(db_path)
    stage = EvidenceStage(
        DshSessionManager(connection), feature_store, artifacts, logs, cassette, tmp_path
    )
    runner = ResearchRunner(
        research_store,
        {
            ResearchStage.PREPARE: PrepareStage(feature_store),
            ResearchStage.EVIDENCE: stage,
        },
    )
    return EvidenceEnvironment(
        research_store, feature_store, artifacts, logs, cassette, connection, stage, runner
    )


async def test_evidence_advances_only_with_traced_three_key_and_counter(
    environment: EvidenceEnvironment,
    as_of: datetime,
) -> None:
    run = await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    assert run.stage is ResearchStage.FORECAST
    bundle = EvidenceBundle.model_validate_json(json.dumps(run.checkpoint["evidence"]))
    assert len(bundle.items) == 4 and bundle.as_of == as_of
    assert [item.role for item in bundle.items] == ["key", "key", "key", "counter"]
    assert all(item.known_at < as_of for item in bundle.items)
    assert all(
        environment.artifacts.get_observation(item.artifact_observation_id) for item in bundle.items
    )
    assert len(environment.logs.read(bundle.session_id)) == 4
    assert environment.connection.calls.count("session/prompt") == 1


@pytest.mark.parametrize(
    "bad",
    [
        "missing_counter",
        "missing_key",
        "foreign",
        "quote",
        "server_field",
        "url_field",
        "duplicate",
        "empty_claim",
        "empty_quote",
        "unknown_role",
    ],
)
async def test_bad_business_response_fails_after_recording_actual_turn(
    environment: EvidenceEnvironment,
    bad: str,
) -> None:
    response = output()
    items = cast(list[dict[str, JsonValue]], response["items"])
    if bad == "missing_counter":
        items.pop()
    elif bad == "missing_key":
        items.pop(0)
    elif bad == "foreign":
        items[0]["source_id"] = "synthetic:unprepared"
    elif bad == "quote":
        items[0]["quote"] = "forged quotation"
    elif bad == "duplicate":
        items[1] = dict(items[0])
    elif bad == "empty_claim":
        items[0]["claim"] = " "
    elif bad == "empty_quote":
        items[0]["quote"] = ""
    elif bad == "unknown_role":
        items[0]["role"] = "prediction"
    elif bad == "url_field":
        items[0]["url"] = "https://example.test/forged"
    else:
        items[0]["known_at"] = "2020-01-01T00:00:00Z"
    environment.connection.response = response
    with pytest.raises(CoreError) as caught:
        await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    assert caught.value.code is ErrorCode.EVIDENCE_INSUFFICIENT
    run = environment.store.get_run("r1")
    assert run is not None and "evidence_execution" in run.checkpoint
    assert "evidence" not in run.checkpoint
