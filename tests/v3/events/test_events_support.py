"""将合成完整日历归档；所有时间均由测试明确注入。"""

import hashlib
from datetime import datetime
from pathlib import Path

from packages.core_v3.events.storage import EventStore
from packages.core_v3.feature_store.calendar_models import (
    CalendarFetch,
    CalendarObservation,
    CalendarSourceSpec,
)
from packages.core_v3.feature_store.calendar_parser import parse_calendar
from packages.core_v3.research.artifacts import ArtifactStore
from tests.v3.feature_store.test_calendar_support import FED_HTML, source, tzif


def environment(root: Path) -> tuple[ArtifactStore, EventStore, CalendarSourceSpec]:
    artifacts = ArtifactStore(root / "events.db", root / "raw")
    return artifacts, EventStore(root / "events.db", artifacts), source(artifacts)


def ingest(
    artifacts: ArtifactStore,
    store: EventStore,
    spec: CalendarSourceSpec,
    received_at: datetime,
    content: bytes = FED_HTML,
):
    raw = artifacts.put(
        content,
        source_id=spec.source_id,
        source_uri=spec.source_uri,
        known_at=received_at,
        media_type="text/html",
    )
    zone = artifacts.put(
        tzif(),
        source_id=spec.timezone_policy.policy_id,
        source_uri="https://pypi.org/project/tzdata/2026.5/",
        known_at=spec.timezone_policy.known_at,
        media_type="application/tzif",
    )
    fetch = CalendarFetch(
        source=spec,
        received_at=received_at,
        complete=True,
        status=200,
        reason=None,
        artifact_observation_id=raw.observation_id,
        response_sha256=hashlib.sha256(content).hexdigest(),
    )
    observations = tuple(
        CalendarObservation(
            source=spec,
            parsed=parsed,
            received_at=received_at,
            artifact_observation_id=raw.observation_id,
            timezone_observation_id=zone.observation_id,
        )
        for parsed in parse_calendar(content, spec, tzif())
    )
    revisions = store.record_fetch(fetch, observations)
    return fetch, observations, revisions
