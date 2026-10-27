"""Shared native revision setup and explicit unit-only corruption operations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from bs4 import BeautifulSoup

from packages.contracts_py.decision_hub_contracts.generated.decision_product_v2 import (
    EventAgendaSnapshotV1,
)
from packages.kernel.decision_hub_kernel.persistence.db import (
    MacroEventVintageRecord,
    RawCaptureRecord,
    as_utc,
)

from .official_schedule_support import ASSETS, OfficialScheduleCase

CALENDAR_HINT = "fed-calendar:fomc:2026-10-28"


@dataclass(frozen=True)
class CalendarRevision:
    before: EventAgendaSnapshotV1
    cutoff: datetime
    new_observation_id: str
    new_event_id: str
    attempt_id: str


def revise_calendar_start(raw: bytes) -> bytes:
    soup = BeautifulSoup(raw, "html.parser")
    panel = next(
        p
        for p in soup.select(".panel")
        if (h := p.select_one(".panel-heading")) is not None
        and "2026 FOMC Meetings" in h.get_text()
    )
    row = next(
        r
        for r in panel.select(".fomc-meeting")
        if (month := r.select_one(".fomc-meeting__month")) is not None
        and month.get_text(strip=True) == "October"
    )
    day = row.select_one(".fomc-meeting__date")
    assert day is not None and day.get_text(strip=True) == "27-28"
    day.string = "26-28"
    return str(soup).encode()


async def calendar_revision(case: OfficialScheduleCase) -> CalendarRevision:
    initial = await case.poll("fed-calendar")
    assert initial.accepted_count > 0
    cutoff = case.now() + timedelta(seconds=1)
    before = case.agenda(cutoff)
    assert [e.stage_id for e in before.entries if e.family == "fomc"] == ["meeting_date"]
    endpoint = ASSETS["fed-calendar"][0]
    case.responses[endpoint] = revise_calendar_start(case.responses[endpoint])
    case.crossing_source, case.crossing_hint, case.cutoff = "fed-calendar", CALENDAR_HINT, cutoff
    result = await case.poll("fed-calendar")
    assert result.accepted_count == 1 and result.revision_count == 1
    rows = case.observations(CALENDAR_HINT)
    assert len(rows) == 2 and rows[0].content_hash != rows[1].content_hash
    parent = case.parent("fed-calendar")
    completed = as_utc(parent.completed_at)
    assert completed is not None and as_utc(rows[1].received_at) <= cutoff < completed
    return CalendarRevision(
        before, cutoff, rows[1].observation_id, rows[1].event_id, parent.attempt_id
    )


def corrupt_calendar(case: OfficialScheduleCase, revision: CalendarRevision, kind: str) -> None:
    with case.database.session() as session:
        capture = (
            session.query(RawCaptureRecord)
            .filter_by(context_id="source:" + revision.attempt_id)
            .one()
        )
        if kind == "archive":
            assert capture.body_hash is not None
            path = case.archive.root / capture.body_hash[:2] / capture.body_hash
            path.write_bytes(path.read_bytes() + b" ")
        elif kind == "parent":
            capture.context_id = "source:synthetic-unbound-parent"
        elif kind == "duplicate":
            values = {
                column.name: getattr(capture, column.name) for column in capture.__table__.columns
            }
            values["capture_id"] += "_duplicate"
            session.add(RawCaptureRecord(**values))
        else:
            assert kind == "vintage"
            vintage = (
                session.query(MacroEventVintageRecord)
                .filter_by(event_id=revision.new_event_id)
                .one()
            )
            vintage.payload_hash = "0" * 64
