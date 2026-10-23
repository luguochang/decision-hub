"""外部 HTTP 仅用 MockTransport；失败和完整原件都留在真实临时库。"""

from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.calendar_adapter import CalendarAdapter
from packages.core_v3.research.cassette import CassetteStore, RecordingTransport, ReplayTransport
from tests.v3.events.test_events_support import environment
from tests.v3.feature_store.test_calendar_support import AT, FED_HTML, tzif


def test_receipt_source_policy_and_full_replay_are_bound(tmp_path: Path) -> None:
    artifacts, store, spec = environment(tmp_path / "live")
    cassettes = CassetteStore(tmp_path / "http.db", tmp_path / "http")
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, content=FED_HTML)

    received = AT + timedelta(seconds=1)
    with httpx.Client(
        transport=RecordingTransport(cassettes, "synthetic-calendar", httpx.MockTransport(handle)),
        trust_env=False,
    ) as client:
        actual = CalendarAdapter(store, artifacts, client, tzif(), lambda: received).collect(spec)
    assert len(calls) == 1 and actual.fetch.complete
    assert actual.observations[0].received_at == received
    assert artifacts.read(actual.fetch.response_sha256 or "") == FED_HTML
    replay_artifacts, replay_store, replay_spec = environment(tmp_path / "replay")
    with httpx.Client(
        transport=ReplayTransport(cassettes, "synthetic-calendar"), trust_env=False
    ) as client:
        replay = CalendarAdapter(
            replay_store, replay_artifacts, client, tzif(), lambda: received
        ).collect(replay_spec)
    assert replay == actual


@pytest.mark.parametrize("kind", ["403", "timeout", "html", "empty", "redirect"])
def test_failed_source_never_returns_empty_calendar_or_retries(tmp_path: Path, kind: str) -> None:
    artifacts, store, spec = environment(tmp_path)
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if kind == "timeout":
            raise httpx.ReadTimeout("synthetic", request=request)
        if kind == "403":
            return httpx.Response(403, text="access denied")
        if kind == "redirect":
            return httpx.Response(302, headers={"Location": "https://example.com"})
        return httpx.Response(200, content=b"" if kind == "empty" else b"<html>challenge</html>")

    with httpx.Client(
        transport=httpx.MockTransport(handle), follow_redirects=True, trust_env=False
    ) as client:
        with pytest.raises(CoreError) as caught:
            CalendarAdapter(
                store, artifacts, client, tzif(), lambda: AT + timedelta(seconds=1)
            ).collect(spec)
    assert caught.value.code == ErrorCode.FEATURE_NOT_FOUND and len(calls) == 1
    fetched = store.fetches(spec.source_id)
    assert len(fetched) == 1 and not fetched[0].complete
    assert store.event_ids() == ()


def test_latest_failed_fetch_does_not_delete_prior_event(tmp_path: Path) -> None:
    artifacts, store, spec = environment(tmp_path)
    responses = iter([httpx.Response(200, content=FED_HTML), httpx.Response(403, text="denied")])
    times = iter([AT + timedelta(seconds=1), AT + timedelta(seconds=2)])
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: next(responses)), trust_env=False
    ) as client:
        adapter = CalendarAdapter(store, artifacts, client, tzif(), lambda: next(times))
        old = adapter.collect(spec)
        with pytest.raises(CoreError):
            adapter.collect(spec)
    view = store.read_as_of(old.revisions[0].event_id, AT + timedelta(seconds=3))
    assert view is not None and view.schedule.status == "scheduled"
    assert not store.fetches(spec.source_id)[-1].complete
