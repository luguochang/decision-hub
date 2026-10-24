"""合成攻击样本只验证回放边界，不计真实历史失败数量。"""

import base64
from pathlib import Path

import httpx
import pytest

from packages.core_v3.evaluation.replay_http import replay_http
from packages.core_v3.evaluation.replay_models import ExchangePin, HttpRecording, Outcome
from packages.core_v3.evaluation.replay_store import ReadOnlyCassetteStore, file_ref
from packages.core_v3.research.cassette import RecordingTransport
from packages.core_v3.research.cassette_storage import CassetteStore


def test_http_replays_all_preceding_exchanges_and_the_original_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = CassetteStore(tmp_path / "source.db", tmp_path / "originals")
    calls = 0

    def actual(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise httpx.ConnectError("synthetic recorded EOF", request=request)
        return httpx.Response(200, content=b"synthetic first original")

    with httpx.Client(
        transport=RecordingTransport(writer, "operation", httpx.MockTransport(actual))
    ) as client:
        client.get("https://synthetic.invalid/first")
        with pytest.raises(httpx.ConnectError):
            client.get("https://synthetic.invalid/second")
    pins = tuple(
        ExchangePin(
            sequence=index,
            original=file_ref(
                tmp_path,
                next(
                    path
                    for path in (tmp_path / "originals").glob("*.json")
                    if f'"sequence":{index},' in path.read_text()
                ),
            ),
            request=writer.load("operation", index).request,
        )
        for index in range(2)
    )
    spec = HttpRecording(
        adapter="http",
        cassette_id="operation",
        database=file_ref(tmp_path, tmp_path / "source.db"),
        directory="originals",
        exchanges=pins,
    )

    def forbidden(*args: object, **kwargs: object) -> httpx.Response:
        raise AssertionError("回放不能发送网络请求")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    outcome = replay_http(tmp_path, spec)
    assert outcome == Outcome(
        kind="error", namespace="http_transport", code="ConnectError", consumed=2
    )
    assert all(path.read_bytes() == body for path, body in before.items())
    readonly = ReadOnlyCassetteStore(tmp_path / "source.db", tmp_path / "originals")
    with pytest.raises(PermissionError):
        readonly.append("operation", pins[0].request)
    response = readonly.load("operation", 0).response
    assert response is not None
    assert base64.b64decode(response.body_b64) == b"synthetic first original"


def test_recording_path_may_not_escape_evidence_root(tmp_path: Path) -> None:
    from pydantic import ValidationError

    from packages.core_v3.evaluation.replay_models import OriginalRef

    for path in ("../outside", "C:/outside", "/absolute", "a/../outside", "a\\b"):
        with pytest.raises(ValidationError):
            OriginalRef(path=path, sha256="a" * 64, byte_length=1)
