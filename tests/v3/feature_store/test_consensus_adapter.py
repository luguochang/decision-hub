"""只替换外部 HTTP，真实临时库证明收取时点、归档和失败原件保留。"""

import json
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.consensus_adapter import EconomicConsensusAdapter
from packages.core_v3.feature_store.consensus_models import FEATURE_TYPE, MACRO_SYMBOL
from packages.core_v3.feature_store.consensus_query import read_consensus_as_of
from packages.core_v3.feature_store.storage import FeatureStore
from tests.v3.feature_store.test_consensus_support import KNOWN, RAW, artifacts, query


def test_full_body_receipt_is_known_and_raw_original_retrievable(tmp_path: Path) -> None:
    now = [KNOWN]
    body = json.dumps([RAW], ensure_ascii=False).encode()
    calls: list[httpx.Request] = []

    class Body(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield body[:20]
            now[0] += timedelta(seconds=2)
            yield body[20:]

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, stream=Body())

    original = artifacts(tmp_path)
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(handle),
            headers={"Authorization": "synthetic-secret"},
            trust_env=False,
        ) as client,
    ):
        result = EconomicConsensusAdapter(features, original, client, lambda: now[0]).collect(
            query()
        )
        assert result.written_count == 1 and result.known_at == now[0]
        item = result.observations[0]
        assert original.read(result.response_sha256) == body
        obs = original.get_observation(item.artifact_observation_id)
        assert obs is not None and obs.known_at == item.known_at == now[0]
        assert obs.source_id == item.source_id and obs.source_uri == item.source_uri
        assert features.get_features_as_of(MACRO_SYMBOL, KNOWN, [FEATURE_TYPE]) == []
        with pytest.raises(CoreError):
            read_consensus_as_of(
                features,
                original,
                event_id=item.event_id,
                metric_id=item.metric.metric_id,
                as_of=now[0],
            )
        assert (
            read_consensus_as_of(
                features,
                original,
                event_id=item.event_id,
                metric_id=item.metric.metric_id,
                as_of=now[0] + timedelta(microseconds=1),
            )
            == item
        )
    assert len(calls) == 1 and calls[0].url.scheme == "https"
    assert calls[0].url.host == "api.tradingeconomics.com"
    assert calls[0].url.path == "/calendar/country/united states/2026-10-01/2026-11-30"
    assert dict(calls[0].url.params) == {"f": "json"}
    assert calls[0].headers["Authorization"] == "synthetic-secret"


@pytest.mark.parametrize(
    "kind",
    [
        "empty",
        "html",
        "api_error",
        "401",
        "429",
        "timeout",
        "conflict",
        "overflow",
        "wrong_metric",
        "duplicate",
    ],
)
def test_unusable_response_never_becomes_partial_success(tmp_path: Path, kind: str) -> None:
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if kind == "timeout":
            raise httpx.ReadTimeout("synthetic-secret arbitrary backend detail", request=request)
        if kind in {"401", "429"}:
            return httpx.Response(int(kind), text="unavailable")
        if kind == "html":
            return httpx.Response(200, text="<html>challenge</html>")
        rows: object = [RAW]
        if kind == "empty":
            rows = []
        if kind == "api_error":
            rows = {"error": "unauthorized"}
        if kind == "conflict":
            rows = [RAW, {**RAW, "Forecast": "4%"}]
        if kind == "overflow":
            rows = [RAW] * 1000
        if kind == "wrong_metric":
            rows = [RAW, {**RAW, "CalendarId": "other", "Event": "Core Inflation Rate YoY"}]
        if kind == "duplicate":
            return httpx.Response(200, content=b'[{"CalendarId":"1","CalendarId":"2"}]')
        return httpx.Response(200, json=rows)

    original = artifacts(tmp_path)
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(handle),
            headers={"Authorization": "synthetic-secret"},
            trust_env=False,
        ) as client,
    ):
        adapter = EconomicConsensusAdapter(features, original, client, lambda: KNOWN)
        with pytest.raises(CoreError) as caught:
            adapter.collect(query())
        assert caught.value.code == ErrorCode.FEATURE_NOT_FOUND
        assert "synthetic-secret" not in str(caught.value)
        assert features.get_features_as_of(MACRO_SYMBOL, KNOWN, [FEATURE_TYPE]) == []
        if kind == "overflow":
            assert caught.value.context["reason"] == "coverage_truncated"
            assert original.read(str(caught.value.context["response_sha256"]))
        if kind == "timeout":
            assert caught.value.context["exception_type"] == "ReadTimeout"
        if kind in {"401", "429"}:
            assert caught.value.context["status"] == int(kind)
    assert len(calls) == 1


def test_missing_credential_is_explicit_before_http_and_query_secret_is_forbidden(tmp_path: Path):
    calls: list[httpx.Request] = []
    original = artifacts(tmp_path)
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(
                lambda request: calls.append(request) or httpx.Response(200)
            ),
            trust_env=False,
        ) as client,
    ):
        with pytest.raises(CoreError) as caught:
            EconomicConsensusAdapter(features, original, client, lambda: KNOWN).collect(query())
        assert caught.value.context["reason"] == "credential_missing"
        assert calls == []
    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(
                lambda request: calls.append(request) or httpx.Response(200)
            ),
            params={"c": "synthetic-secret"},
            headers={"Authorization": "synthetic-secret"},
        ) as client,
    ):
        with pytest.raises(CoreError):
            EconomicConsensusAdapter(features, original, client, lambda: KNOWN).collect(query())
    assert calls == []


def test_redirect_is_not_followed_even_when_injected_client_enables_it(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(302, headers={"Location": "https://example.com/steal"})

    with (
        FeatureStore(tmp_path / "features.db") as features,
        httpx.Client(
            transport=httpx.MockTransport(handle),
            follow_redirects=True,
            headers={"Authorization": "synthetic-secret"},
            trust_env=False,
        ) as client,
    ):
        with pytest.raises(CoreError):
            EconomicConsensusAdapter(features, artifacts(tmp_path), client, lambda: KNOWN).collect(
                query()
            )
    assert len(calls) == 1
