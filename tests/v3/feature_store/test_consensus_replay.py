"""录制前保护认证信息，断网且无凭据的纯回放必须重建同一观察。"""

import gzip
import io
import json
import logging
import socket
import zlib
from pathlib import Path
from typing import cast

import httpx
import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.consensus_adapter import EconomicConsensusAdapter
from packages.core_v3.feature_store.consensus_auth import ConsensusSafeTransport
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.cassette import CassetteStore, RecordingTransport, ReplayTransport
from tests.v3.feature_store.test_consensus_support import KNOWN, RAW, artifacts, query

SECRET = "synthetic-TE-secret-not-a-real-key"


def test_new_logger_with_last_resort_handler_does_not_leak_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = io.StringIO()
    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    monkeypatch.setattr(logging, "lastResort", logging.StreamHandler(output))

    def handle(_: httpx.Request) -> httpx.Response:
        logging.getLogger("consensus-new-last-resort-logger").warning("Authorization=%s", SECRET)
        return httpx.Response(200, json=[RAW])

    with httpx.Client(
        transport=ConsensusSafeTransport(httpx.MockTransport(handle)),
        headers={"Authorization": SECRET},
        trust_env=False,
    ) as client:
        client.get("https://api.tradingeconomics.com/calendar")
    assert SECRET not in output.getvalue()
    assert "[REDACTED]" in output.getvalue()


def test_replay_requires_original_receipt_clock_instead_of_using_offline_now(
    tmp_path: Path,
) -> None:
    calls: list[httpx.Request] = []
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(
                lambda request: calls.append(request) or httpx.Response(200, json=[RAW])
            ),
            trust_env=False,
        ) as client,
    ):
        with pytest.raises(CoreError) as caught:
            EconomicConsensusAdapter(features, artifacts(tmp_path), client, replay=True).collect(
                query()
            )
        assert caught.value.context["reason"] == "replay_receipt_clock_required"
    assert calls == []


def test_numeric_replay_flag_cannot_bypass_missing_live_credential(tmp_path: Path) -> None:
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[RAW])),
            trust_env=False,
        ) as client,
    ):
        with pytest.raises(CoreError) as caught:
            EconomicConsensusAdapter(
                features, artifacts(tmp_path), client, lambda: KNOWN, replay=cast(bool, 1)
            ).collect(query())
        assert caught.value.context["reason"] == "invalid_replay_mode"


def test_record_close_reopen_and_credentialless_replay_without_socket(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cassettes = CassetteStore(tmp_path / "cassette.db", tmp_path / "http")
    transport = ConsensusSafeTransport(
        httpx.MockTransport(lambda _: httpx.Response(200, json=[RAW]))
    )
    with (
        FeatureStore(tmp_path / "live.db") as features,
        httpx.Client(
            transport=RecordingTransport(cassettes, "synthetic-consensus", transport),
            headers={"Authorization": SECRET},
            trust_env=False,
        ) as client,
    ):
        expected = EconomicConsensusAdapter(
            features, artifacts(tmp_path, features.db_path), client, lambda: KNOWN
        ).collect(query())
        assert SECRET not in repr(client) and SECRET not in repr(transport)
    assert all(SECRET not in path.read_text("utf-8") for path in cassettes.directory.iterdir())
    reopened = CassetteStore(cassettes.db_path, cassettes.directory)

    def no_socket(*args: object, **kwargs: object) -> None:
        raise AssertionError("回放不得联网")

    monkeypatch.setattr(socket.socket, "connect", no_socket)
    with (
        FeatureStore(tmp_path / "replay.db") as features,
        httpx.Client(
            transport=ReplayTransport(reopened, "synthetic-consensus"),
            trust_env=False,
        ) as client,
    ):
        actual = EconomicConsensusAdapter(
            features, artifacts(tmp_path, features.db_path), client, lambda: KNOWN, replay=True
        ).collect(query())
        assert actual == expected


def _synthetic_failure(kind: str, request: httpx.Request) -> httpx.Response:
    if kind == "timeout":
        raise httpx.ReadTimeout(f"provider detail contains {SECRET}", request=request)
    if kind == "runtime":
        raise RuntimeError(f"provider bug contains {SECRET}")
    if kind == "core_error":
        raise CoreError(ErrorCode.FEATURE_NOT_FOUND, SECRET, provider_context=SECRET)
    if kind == "echo_header":
        return httpx.Response(200, json=[RAW], headers={"X-Echo": SECRET})
    if kind in {
        "gzip",
        "nested_gzip",
        "deflate",
        "escaped_json",
        "unknown_encoding",
        "broken_encoding",
    }:
        body = json.dumps([{**RAW, "Extra": SECRET}]).encode()
        encoding = "identity"
        if kind == "escaped_json":
            body = body.replace(
                SECRET.encode(), "".join(f"\\u{ord(c):04x}" for c in SECRET).encode()
            )
        if kind in {"gzip", "nested_gzip"}:
            body, encoding = gzip.compress(body), "gzip"
        if kind == "nested_gzip":
            body, encoding = gzip.compress(body), "gzip, gzip"
        if kind == "deflate":
            body, encoding = zlib.compress(body), "deflate"
        if kind == "unknown_encoding":
            body, encoding = gzip.compress(body), "unsupported-codec"
        if kind == "broken_encoding":
            body, encoding = b"not-valid-gzip", "gzip"
        return httpx.Response(
            200, headers={"Content-Encoding": encoding}, stream=httpx.ByteStream(body)
        )
    return httpx.Response(200, text=SECRET)


@pytest.mark.parametrize(
    "kind",
    [
        "timeout",
        "runtime",
        "core_error",
        "echo_body",
        "echo_header",
        "gzip",
        "nested_gzip",
        "deflate",
        "escaped_json",
        "unknown_encoding",
        "broken_encoding",
    ],
)
def test_secret_is_removed_before_recording_even_in_backend_error_or_echo(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    kind: str,
) -> None:
    cassettes = CassetteStore(tmp_path / "cassette.db", tmp_path / "http")
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        logging.getLogger("httpcore.synthetic").debug("Authorization=%s", SECRET)
        return _synthetic_failure(kind, request)

    caplog.set_level(logging.DEBUG)
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=RecordingTransport(
                cassettes,
                "synthetic-secret-failure",
                ConsensusSafeTransport(httpx.MockTransport(handle)),
            ),
            headers={"Authorization": SECRET},
            trust_env=False,
        ) as client,
    ):
        with pytest.raises(CoreError) as caught:
            EconomicConsensusAdapter(features, artifacts(tmp_path), client, lambda: KNOWN).collect(
                query()
            )
    assert len(calls) == 1
    assert SECRET not in str(caught.value) and SECRET not in caplog.text
    exchange = cassettes.load("synthetic-secret-failure", 0)
    assert exchange.error is not None and SECRET not in exchange.error.message
    if kind == "timeout":
        assert exchange.error.type == "ReadTimeout"
    assert all(SECRET not in path.read_text("utf-8") for path in cassettes.directory.iterdir())
