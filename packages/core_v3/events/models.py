"""语义版本与收取观察分层；历史版本不因当前来源更新而改变。"""

from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator

from packages.core_v3.feature_store.calendar_models import (
    CalendarFetch,
    CalendarModel,
    CalendarObservation,
    EventSchedule,
    Sha256,
)
from packages.core_v3.feature_store.consensus_models import digest, utc

EMPTY_HASH = digest(None)


class EventRevision(CalendarModel):
    schema_version: Literal[1] = 1
    version: int = Field(ge=1, strict=True)
    schedule: EventSchedule
    first_known_at: datetime
    previous_hash: Sha256

    @field_validator("first_known_at")
    @classmethod
    def aware(cls, value: datetime) -> datetime:
        return utc(value)

    @property
    def event_id(self) -> str:
        return self.schedule.event_id

    @property
    def revision_hash(self) -> str:
        return digest(self.model_dump(mode="json"))


class CalendarEventView(CalendarModel):
    revision: EventRevision
    observation: CalendarObservation
    fetch: CalendarFetch

    @property
    def schedule(self) -> EventSchedule:
        return self.revision.schedule


class CalendarCollection(CalendarModel):
    fetch: CalendarFetch
    observations: tuple[CalendarObservation, ...]
    revisions: tuple[EventRevision, ...]
