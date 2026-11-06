"""One collection-wide ConnectError recovery retains authenticated hourly originals."""

import asyncio
import json
from collections.abc import Callable, Generator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from packages.kernel.decision_hub_kernel.application import perpetual_base_rate_source as source
from packages.kernel.decision_hub_kernel.application.okx_perpetual_source import OKXPerpetualSource
from packages.kernel.decision_hub_kernel.persistence.db import Database, RawCaptureRecord
from packages.provider_adapters.research import raw_capture
from packages.provider_adapters.research.raw_capture import CapturingAsyncClient, RawBodyArchive

AT = datetime(2026, 11, 6, 12, 10, tzinfo=UTC)
INST = "BTC-USDT-SWAP"
HOUR_MS = 3_600_000


@dataclass
class Case:
    database: Database
    archive: RawBodyArchive
    source: OKXPerpetualSource


@pytest.fixture
def case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Case, None, None]:
    monkeypatch.setenv("DECISION_HUB_DATA_DIR", str(tmp_path / "data"))
    database = Database("sqlite:///" + (tmp_path / "captures.sqlite3").as_posix())
    RawCaptureRecord.__table__.create(database.engine)
    archive = RawBodyArchive(tmp_path / "raw")
    monkeypatch.setattr(source, "utcnow", lambda: AT)
    monkeypatch.setattr(raw_capture, "datetime", SimpleNamespace(now=lambda _tz=None: AT))
    try:
        yield Case(database, archive, OKXPerpetualSource(database, archive))
    finally:
        database.engine.dispose()


def rows(case: Case) -> list[RawCaptureRecord]:
    with case.database.session() as session:
        return list(session.scalars(select(RawCaptureRecord)))


def page(request: httpx.Request, *, count: int = 100) -> httpx.Response:
    cursor = int(request.url.params["after"])
    data = [[str(cursor - HOUR_MS * (i + 1)), "100", "100", "100", "100", "1", "1", "1", "1"]
            for i in range(count)]
    return httpx.Response(200, json={"code": "0", "data": data}, request=request)


def install_http(monkeypatch: pytest.MonkeyPatch, handler: Callable) -> list[httpx.Request]:
    requests = []

    async def bounded(request):
        requests.append(request)
        assert request.extensions["timeout"] == {
            key: 15 for key in ("connect", "read", "write", "pool")
        }
        value = handler(request)
        return await value if asyncio.iscoroutine(value) else value

    def client(**options):
        return CapturingAsyncClient(**options, transport=httpx.MockTransport(bounded))

    monkeypatch.setattr(source, "CapturingAsyncClient", client)
    return requests


@pytest.mark.parametrize("failed_page", [0, 3])
def test_one_connection_failure_recovers_same_page_and_original_reader(
    case, monkeypatch, failed_page
):
    seen = set()
    first_cursor = int(AT.replace(minute=0).timestamp() * 1000)
    failure_cursor = first_cursor - failed_page * 100 * HOUR_MS

    def handler(request):
        cursor = int(request.url.params["after"])
        if cursor == failure_cursor and cursor not in seen:
            seen.add(cursor)
            raise httpx.ConnectError("recorded-connect-failure", request=request)
        return page(request)

    requests = install_http(monkeypatch, handler)
    history = asyncio.run(source.collect_hourly_history(case.source, inst_id=INST))
    saved = rows(case)
    failures = [row for row in saved if row.error_code]
    success = [row for row in saved if row.status_code == 200]
    assert len(requests) == len(saved) == 23
    assert len(failures) == 1 and failures[0].error_code == "ConnectError"
    assert failures[0].body_ref is None and failures[0].body_hash is None
    assert requests[failed_page].url == requests[failed_page + 1].url
    assert saved[failed_page].context_id == saved[failed_page + 1].context_id
    assert len({row.capture_id for row in saved}) == 23
    assert len(history.capture_ids) == 22
    assert set(history.capture_ids) == {row.capture_id for row in success}
    assert failures[0].capture_id not in history.capture_ids
    with case.database.session() as session:
        result = source.read_direction_base_rate_in_session(
            session, case.archive, inst_id=INST, capture_ids=history.capture_ids,
            as_of=history.as_of, threshold_fraction="0.001", horizon_seconds=14400,
        )
    assert result["status"] == "available"
    assert result["window_90d"]["samples"] == 2157
    assert result["window_90d"]["missing_closes"] == 0
    assert result["window_90d"]["counts"] == {"up": 0, "neutral": 2157, "down": 0}
    for row in success:
        assert len(case.archive.read(row.body_ref)) == row.byte_count


def test_two_connection_failures_stop_after_two_archived_attempts(case, monkeypatch):
    def handler(request):
        raise httpx.ConnectError("still-disconnected", request=request)

    requests = install_http(monkeypatch, handler)
    assert asyncio.run(source.collect_hourly_history_or_none(case.source, inst_id=INST)) is None
    assert len(requests) == 2
    saved = rows(case)
    assert len(saved) == 2 and all(row.error_code == "ConnectError" for row in saved)
    assert requests[0].url == requests[1].url
    assert saved[0].context_id == saved[1].context_id
    assert saved[0].capture_id != saved[1].capture_id


def test_connection_recovery_budget_is_shared_across_pages(case, monkeypatch):
    attempts = 0

    def handler(request):
        nonlocal attempts
        attempts += 1
        if attempts in (1, 3):
            raise httpx.ConnectError("different-page-failure", request=request)
        return page(request)

    requests = install_http(monkeypatch, handler)
    assert asyncio.run(source.collect_hourly_history_or_none(case.source, inst_id=INST)) is None
    assert len(requests) == 3
    assert requests[0].url == requests[1].url
    assert requests[2].url != requests[1].url
    assert [row.error_code for row in rows(case)] == ["ConnectError", None, "ConnectError"]


@pytest.mark.parametrize("error_type", [httpx.ReadError, httpx.ReadTimeout, httpx.ConnectTimeout,
                                         httpx.RemoteProtocolError])
def test_other_transport_failures_have_no_connection_retry(case, monkeypatch, error_type):
    def handler(request):
        raise error_type("not-a-connect-error", request=request)

    requests = install_http(monkeypatch, handler)
    assert asyncio.run(source.collect_hourly_history_or_none(case.source, inst_id=INST)) is None
    assert len(requests) == 1
    assert [row.error_code for row in rows(case)] == [error_type.__name__]


@pytest.mark.parametrize("status", [403, 429, 500])
def test_http_status_failure_is_not_retried(case, monkeypatch, status):
    requests = install_http(
        monkeypatch,
        lambda request: httpx.Response(status, json={"error": "denied"}, request=request),
    )
    assert asyncio.run(source.collect_hourly_history_or_none(case.source, inst_id=INST)) is None
    assert len(requests) == 1
    saved = rows(case)
    assert len(saved) == 1 and saved[0].status_code == status
    assert case.archive.read(saved[0].body_ref) == b'{"error":"denied"}'


def test_invalid_confirmed_original_is_not_retried(case, monkeypatch):
    def handler(request):
        value = json.loads(page(request).content)
        value["data"][0][8] = "0"
        return httpx.Response(200, json=value, request=request)

    requests = install_http(monkeypatch, handler)
    assert asyncio.run(source.collect_hourly_history_or_none(case.source, inst_id=INST)) is None
    assert len(requests) == 1 and len(rows(case)) == 1
    assert rows(case)[0].status_code == 200


def test_collection_page_bound_does_not_expand_after_recovery(case, monkeypatch):
    attempts = 0

    def handler(request):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("one-recovery", request=request)
        return page(request, count=1)

    requests = install_http(monkeypatch, handler)
    history = asyncio.run(source.collect_hourly_history(case.source, inst_id=INST))
    assert len(requests) == 26 and len(history.capture_ids) == 25
    assert len(rows(case)) == 26


def test_collection_deadline_includes_recovery_without_retrying_timeout(case, monkeypatch):
    attempts = 0
    actual_wait_for = asyncio.wait_for

    async def handler(request):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("recover-then-stall", request=request)
        await asyncio.Future()

    async def compressed_deadline(awaitable, timeout):
        assert timeout == 60
        return await actual_wait_for(awaitable, 0.01)

    requests = install_http(monkeypatch, handler)
    monkeypatch.setattr(source.asyncio, "wait_for", compressed_deadline)
    assert asyncio.run(source.collect_hourly_history_or_none(case.source, inst_id=INST)) is None
    assert len(requests) == 2
    assert [row.error_code for row in rows(case)] == ["ConnectError"]


def test_cancellation_after_recovery_propagates_without_another_attempt(case, monkeypatch):
    started = asyncio.Event()
    attempts = 0

    async def handler(request):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("recover-then-cancel", request=request)
        started.set()
        await asyncio.Future()

    requests = install_http(monkeypatch, handler)

    async def run():
        task = asyncio.create_task(source.collect_hourly_history_or_none(case.source, inst_id=INST))
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert len(requests) == 2
    assert [row.error_code for row in rows(case)] == ["ConnectError"]
