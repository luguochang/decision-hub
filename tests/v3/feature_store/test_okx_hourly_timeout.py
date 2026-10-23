"""真实公开 OKX 读取超时原件可以离线复现，不自动重新请求。"""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.okx_adapter import OKXAdapter
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.cassette import CassetteStore, ReplayTransport
from packages.core_v3.research.cassette_storage import Exchange

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/http/okx_hourly_read_timeout.json"


def test_real_hourly_read_timeout_preserves_safe_exception_type_without_retry(
    tmp_path: Path,
) -> None:
    document: dict[str, object] = json.loads(FIXTURE.read_bytes())
    exchange = Exchange.model_validate_json(json.dumps(document["exchange"]))
    assert (
        hashlib.sha256(exchange.model_dump_json().encode()).hexdigest()
        == document["original_sha256"]
    )
    assert exchange.cassette_id == "okx-hourly-20261023T171459170046Z:BTC-USDT-PERP"
    assert exchange.sequence == 6 and exchange.error is not None and exchange.response is None
    assert exchange.error.type == "ReadTimeout"
    cassettes = CassetteStore(tmp_path / "recording.sqlite3", tmp_path / "originals")
    cassettes.append("portable:hourly-timeout", exchange.request, error=exchange.error)
    replay = ReplayTransport(cassettes, "portable:hourly-timeout")
    url = httpx.URL(exchange.request.url)
    end = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(url.params["after"]))
    with (
        FeatureStore(tmp_path / "features.sqlite3") as store,
        httpx.Client(transport=replay, headers=dict(exchange.request.headers)) as client,
    ):
        with pytest.raises(CoreError) as caught:
            OKXAdapter(store, client).collect_hourly_klines(
                "BTC-USDT-PERP", end - timedelta(hours=1), end
            )
        assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND
        assert caught.value.context["reason"] == "http_error"
        assert caught.value.context["exception_type"] == "ReadTimeout"
        assert replay.sequence == 1
        assert (
            store.get_features_as_of(
                "BTC-USDT-PERP", datetime.max.replace(tzinfo=UTC), ["kline_1h"]
            )
            == []
        )


def test_hourly_http_status_failure_preserves_integer_status_without_retry(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []

    def unavailable(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(503, text="unavailable")

    end = datetime(2026, 10, 23, tzinfo=UTC)
    with (
        FeatureStore(tmp_path / "status.sqlite3") as store,
        httpx.Client(transport=httpx.MockTransport(unavailable)) as client,
        pytest.raises(CoreError) as caught,
    ):
        OKXAdapter(store, client).collect_hourly_klines(
            "BTC-USDT-PERP", end - timedelta(hours=1), end
        )
    assert caught.value.context["exception_type"] == "HTTPStatusError"
    assert caught.value.context["status"] == 503 and len(calls) == 1
