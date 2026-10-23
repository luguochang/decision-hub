import asyncio
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.evaluator_models import EPOCH, MINUTE, minute_url
from packages.core_v3.monitoring.minute_source import MinuteSource
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore, ReplayTransport

from .test_checks import NOW


def raw(minute: int, *, confirm: str = "1") -> list[str]:
    opened = NOW + (minute - 1) * MINUTE
    return [
        str((opened - EPOCH) // timedelta(milliseconds=1)),
        "80000",
        "80001",
        "79999",
        "80000.000000000000000001",
        "1",
        "1",
        "1",
        confirm,
    ]


async def test_actual_http_receipt_freezes_latest_complete_bar_and_reopens_original(
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "source.sqlite3", tmp_path / "originals")
    cassettes = CassetteStore(artifacts.db_path, tmp_path / "cassettes")
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, json={"code": "0", "data": [raw(2, confirm="0"), raw(1), raw(0)]}
        )

    source = MinuteSource(
        artifacts,
        cassettes,
        lambda: httpx.MockTransport(handle),
        lambda: NOW + MINUTE + timedelta(seconds=2),
    )
    point = await source.collect("BTC-USDT-PERP", NOW + MINUTE)
    assert len(seen) == 1 and str(seen[0].url) == minute_url("BTC-USDT-PERP", NOW + MINUTE)
    assert point.price == "80000.000000000000000001"
    assert point.reference.known_at == source.clock()
    assert source.restore(point.reference, "BTC-USDT-PERP") == point
    assert source.last_cassette_id is not None
    assert cassettes.load(source.last_cassette_id, 0).response is not None
    (artifacts.directory / point.reference.content_sha256).write_bytes(b"tamper")
    with pytest.raises(CoreError):
        source.restore(point.reference, "BTC-USDT-PERP")


async def test_stale_response_is_not_fallback_and_is_still_recorded(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "source.sqlite3", tmp_path / "originals")
    cassettes = CassetteStore(artifacts.db_path, tmp_path / "cassettes")
    source = MinuteSource(
        artifacts,
        cassettes,
        lambda: httpx.MockTransport(
            lambda _: httpx.Response(200, json={"code": "0", "data": [raw(0)]})
        ),
        lambda: NOW + MINUTE + timedelta(seconds=2),
    )
    with pytest.raises(CoreError):
        await source.collect("BTC-USDT-PERP", NOW + MINUTE)
    assert source.last_cassette_id is not None
    assert cassettes.load(source.last_cassette_id, 0).response is not None


async def test_absolute_request_deadline_is_recorded_without_retry(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "source.sqlite3", tmp_path / "originals")
    cassettes = CassetteStore(artifacts.db_path, tmp_path / "cassettes")
    calls: list[httpx.Request] = []

    async def slow(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        await asyncio.sleep(0.1)
        return httpx.Response(200, json={"code": "0", "data": [raw(1)]})

    source = MinuteSource(
        artifacts,
        cassettes,
        lambda: httpx.MockTransport(slow),
        lambda: NOW + MINUTE + timedelta(seconds=2),
    )
    with pytest.raises(CoreError):
        await source.collect("BTC-USDT-PERP", NOW + MINUTE, timeout_seconds=0.01)
    assert len(calls) == 1 and source.last_cassette_id is not None
    assert cassettes.load(source.last_cassette_id, 0).error is not None
    with httpx.Client(
        transport=ReplayTransport(cassettes, source.last_cassette_id), trust_env=False
    ) as replay:
        with pytest.raises(httpx.ReadTimeout):
            replay.get(minute_url("BTC-USDT-PERP", NOW + MINUTE))
