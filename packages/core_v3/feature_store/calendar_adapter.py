"""官方公开日历收取后归档；完整失败事实与旧日历分开保存。"""

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime

import httpx

from packages.core_v3.errors import CoreError
from packages.core_v3.events.models import CalendarCollection
from packages.core_v3.events.storage import EventStore
from packages.core_v3.feature_store.calendar_models import (
    CalendarFetch,
    CalendarObservation,
    CalendarSourceSpec,
)
from packages.core_v3.feature_store.calendar_parser import parse_calendar
from packages.core_v3.feature_store.calendar_sources import (
    pinned_zone,
    unavailable,
    verify_timezone_policy,
)
from packages.core_v3.feature_store.consensus_models import utc
from packages.core_v3.research.artifacts import ArtifactStore


class CalendarAdapter:
    def __init__(
        self,
        events: EventStore,
        artifacts: ArtifactStore,
        client: httpx.Client,
        tzif: bytes,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.events, self.artifacts, self.client = events, artifacts, client
        self.tzif, self.clock = bytes(tzif), clock

    def collect(self, source: CalendarSourceSpec) -> CalendarCollection:
        try:
            checked = CalendarSourceSpec.model_validate(
                source.model_dump(mode="python", warnings="error")
            )
        except (ValueError, TypeError):
            raise unavailable("calendar_source_invalid") from None
        verify_timezone_policy(checked, self.artifacts)
        pinned_zone(checked.timezone_policy, self.tzif)
        response, received = self._request(checked)
        raw = self.artifacts.put(
            response.content,
            source_id=checked.source_id,
            source_uri=checked.source_uri,
            known_at=received,
            media_type="text/html",
        )
        metadata = {
            "source": checked,
            "received_at": received,
            "status": response.status_code,
            "artifact_observation_id": raw.observation_id,
            "response_sha256": hashlib.sha256(response.content).hexdigest(),
        }
        if response.status_code != 200:
            self.events.record_fetch(
                CalendarFetch.model_validate(
                    {**metadata, "complete": False, "reason": "http_status"}
                )
            )
            raise unavailable("calendar_http_status", status=response.status_code)
        try:
            parsed = parse_calendar(response.content, checked, self.tzif)
        except CoreError as error:
            self.events.record_fetch(
                CalendarFetch.model_validate(
                    {**metadata, "complete": False, "reason": "parser_unavailable"}
                )
            )
            raise error
        zone = self.artifacts.put(
            self.tzif,
            source_id=checked.timezone_policy.policy_id,
            source_uri="https://pypi.org/project/tzdata/2026.5/",
            known_at=checked.timezone_policy.known_at,
            media_type="application/tzif",
        )
        observations = tuple(
            CalendarObservation(
                source=checked,
                parsed=item,
                received_at=received,
                artifact_observation_id=raw.observation_id,
                timezone_observation_id=zone.observation_id,
            )
            for item in parsed
        )
        fetch = CalendarFetch.model_validate({**metadata, "complete": True, "reason": None})
        revisions = self.events.record_fetch(fetch, observations)
        return CalendarCollection(fetch=fetch, observations=observations, revisions=revisions)

    def _request(self, source: CalendarSourceSpec) -> tuple[httpx.Response, datetime]:
        try:
            response = self.client.get(source.source_uri, follow_redirects=False)
            return response, utc(self.clock())
        except httpx.HTTPError as error:
            fetch = CalendarFetch(
                source=source,
                received_at=utc(self.clock()),
                complete=False,
                status=None,
                reason=f"http_error:{type(error).__name__}",
                artifact_observation_id=None,
                response_sha256=None,
            )
            self.events.record_fetch(fetch)
            raise unavailable("calendar_http_error", exception_type=type(error).__name__) from None
