"""Normal production imports and private native ingestion for schedule regressions."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from sqlalchemy import select

from packages.contracts_py.decision_hub_contracts.generated.decision_product_v2 import (
    EventAgendaSnapshotV1,
)
from packages.contracts_py.decision_hub_contracts.models import SourceManifest, TextEnvelope
from packages.kernel.decision_hub_kernel.application.admission import AdmissionService
from packages.kernel.decision_hub_kernel.application.perpetual_event_agenda import (
    collect_event_agenda_in_session,
    read_event_agenda_in_session,
)
from packages.kernel.decision_hub_kernel.application.source_ingest import (
    SourceIngestionService,
    SourceIngestResult,
)
from packages.kernel.decision_hub_kernel.persistence.db import (
    Database,
    ObservationRecord,
    RawCaptureRecord,
    SourcePollAttemptRecord,
)
from packages.kernel.decision_hub_kernel.ports.sources import SourceConnector
from packages.provider_adapters.research.raw_capture import (
    CaptureBatch,
    RawBodyArchive,
    capture_scope,
)
from packages.source_adapters.official_feeds import calendar, fomc_policy, html_calendar
from packages.source_adapters.official_feeds.presets import official_source_presets

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "tests/fixtures/official_schedule"
START = datetime(2026, 10, 27, tzinfo=UTC)
END = datetime(2026, 10, 30, tzinfo=UTC)
ASSETS = {
    "fed-calendar": (
        "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
        "fed_calendar.html",
    ),
    "fomc-stage-policy": (
        "https://www.federalreserve.gov/newsevents/pressreleases/monetary20240809a.htm",
        "fomc_policy_2026.html",
    ),
    "bea-calendar": (
        "https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics",
        "bea_calendar.ics",
    ),
    "bls-calendar": (
        "https://www.bls.gov/schedule/news_release/bls.ics",
        "controlled_nfp_date_only.ics",
    ),
}


def fixture_body(name: str) -> bytes:
    body = (FIXTURES / name).read_bytes()
    metadata = json.loads((FIXTURES / "manifest.json").read_text())["fixtures"][name]
    assert hashlib.sha256(body).hexdigest() == metadata["body_sha256"]
    assert len(body) == metadata["body_bytes"]
    return body


class Registry:
    def __init__(self) -> None:
        self.sources = {
            source.manifest.source_id: source
            for source in official_source_presets()
            if source.manifest.source_id in ASSETS
        }
        assert set(self.sources) == set(ASSETS)

    def manifests(self) -> list[SourceManifest]:
        return [source.manifest for source in self.sources.values()]

    def get(self, source_id: str) -> SourceConnector:
        return self.sources[source_id]


@dataclass
class OfficialScheduleCase:
    database: Database
    archive: RawBodyArchive
    clock: list[datetime]
    responses: dict[str, bytes] = field(default_factory=dict)
    attempts: dict[str, list[str]] = field(default_factory=dict)
    crossing_source: str | None = None
    crossing_hint: str | None = None
    cutoff: datetime | None = None
    running_agenda: EventAgendaSnapshotV1 | None = None
    inject_parent_error: bool = False
    parent_error: str | None = None
    ingestion: SourceIngestionService = field(init=False)

    def __post_init__(self) -> None:
        self.ingestion = SourceIngestionService(
            self.database,
            Registry(),
            admission=AdmissionService(self.database, clock=self.now),
            clock=self.now,
            strategy_selector=RecordOnlySelector(self),
            poll_context=self.capture,
        )
        self.responses = {url: fixture_body(name) for url, name in ASSETS.values()}

    def now(self) -> datetime:
        self.clock[0] += timedelta(microseconds=100)
        return self.clock[0]

    def persist_capture(self, value: dict[str, Any]) -> None:
        with self.database.session() as session:
            session.add(RawCaptureRecord(**value))

    @contextmanager
    def capture(
        self, attempt_id: str, manifest: SourceManifest
    ) -> Generator[CaptureBatch, None, None]:
        self.attempts.setdefault(manifest.source_id, []).append(attempt_id)
        batch = CaptureBatch(
            "source:" + attempt_id, manifest.version, self.archive, self.persist_capture
        )
        with capture_scope(batch):
            yield batch

    async def poll(self, source_id: str) -> SourceIngestResult:
        result = await self.ingestion.poll_once(source_id)
        assert result.error_code is None and result.run_targets == ()
        return result

    def agenda(self, at: datetime | None = None, end: datetime = END) -> EventAgendaSnapshotV1:
        with self.database.session() as session:
            return cast(
                EventAgendaSnapshotV1,
                collect_event_agenda_in_session(
                    session,
                    archive=self.archive,
                    as_of=at or self.now(),
                    instrument_refs=[dict(ref="test:unit-instrument", hash="a" * 64)],
                    window_end=end,
                ),
            )

    def reopen(self, saved: EventAgendaSnapshotV1) -> EventAgendaSnapshotV1:
        with self.database.session() as session:
            return read_event_agenda_in_session(
                session,
                saved,
                archive=self.archive,
            )

    def parent(self, source_id: str) -> SourcePollAttemptRecord:
        with self.database.session() as session:
            parent = session.get(SourcePollAttemptRecord, self.attempts[source_id][-1])
            assert parent is not None
            return parent

    def observations(self, hint: str) -> list[ObservationRecord]:
        with self.database.session() as session:
            return list(
                session.scalars(
                    select(ObservationRecord)
                    .where(
                        ObservationRecord.event_hint == hint,
                    )
                    .order_by(ObservationRecord.received_at)
                ).all()
            )


class RecordOnlySelector:
    record_only_allowed = True

    def __init__(self, case: OfficialScheduleCase) -> None:
        self.case = case

    def __call__(self, manifest: SourceManifest, envelope: TextEnvelope) -> tuple[str, ...]:
        case = self.case
        if manifest.source_id != case.crossing_source or envelope.event_hint != case.crossing_hint:
            return ()
        assert case.cutoff is not None
        with case.database.session() as session:
            parent = session.get(SourcePollAttemptRecord, case.attempts[manifest.source_id][-1])
            assert parent is not None and parent.status == "running" and parent.completed_at is None
            observation = session.scalar(
                select(ObservationRecord).where(
                    ObservationRecord.content_hash == envelope.content_hash,
                )
            )
            assert observation is not None and envelope.received_at <= case.cutoff
            if case.inject_parent_error:
                parent.error_code = case.parent_error
        case.running_agenda = case.agenda(case.cutoff)
        case.clock[0] = case.cutoff + timedelta(milliseconds=1)
        return ()


class _ClockType(type):
    def __instancecheck__(cls, value: object) -> bool:
        return isinstance(value, datetime)


def install_clock(monkeypatch: pytest.MonkeyPatch, case: OfficialScheduleCase) -> None:
    class ReplayClock(datetime, metaclass=_ClockType):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:
            value = case.now()
            return value.astimezone(tz) if tz is not None else value.replace(tzinfo=None)

    for module in (calendar, html_calendar, fomc_policy):
        monkeypatch.setattr(module, "datetime", ReplayClock)
    from packages.provider_adapters.research import raw_capture

    monkeypatch.setattr(raw_capture, "datetime", ReplayClock)


def install_transport(monkeypatch: pytest.MonkeyPatch, case: OfficialScheduleCase) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=case.responses[str(request.url)], request=request)

    transport = httpx.MockTransport(respond)

    def replay_transport(self: httpx.AsyncClient, url: httpx.URL) -> httpx.MockTransport:
        return transport

    monkeypatch.setattr(httpx.AsyncClient, "_transport_for_url", replay_transport)


@pytest.fixture
def official_schedule_case(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[OfficialScheduleCase, None, None]:
    monkeypatch.setenv("DECISION_HUB_DATA_DIR", str(tmp_path / "data"))
    database = Database("sqlite:///" + (tmp_path / "official_schedule.sqlite3").as_posix())
    database.create_all()
    case = OfficialScheduleCase(database, RawBodyArchive(tmp_path / "raw"), [START])
    install_clock(monkeypatch, case)
    install_transport(monkeypatch, case)
    try:
        yield case
    finally:
        database.engine.dispose()
