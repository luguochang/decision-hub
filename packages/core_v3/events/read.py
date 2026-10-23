"""在同一 SQLite 读快照中核验完整追加链；只用当时可知的观察返回状态。"""

import hashlib
import sqlite3
from typing import cast

from pydantic import BaseModel

from packages.core_v3.events.models import EMPTY_HASH, CalendarEventView, EventRevision
from packages.core_v3.events.proof import mismatch, verify_fetch, verify_observation
from packages.core_v3.feature_store.calendar_models import CalendarFetch, CalendarObservation
from packages.core_v3.feature_store.consensus_models import canonical, digest
from packages.core_v3.research.artifacts import ArtifactStore

type RevisionRow = tuple[str, int, str, str, str, str, str]
type ObservationRow = tuple[str, int, int, str, str, str, str, str, str, str]


def decoded[T: BaseModel](kind: type[T], raw: str, sha: str) -> T:
    try:
        item = kind.model_validate_json(raw)
        if (
            hashlib.sha256(raw.encode()).hexdigest() != sha
            or canonical(item.model_dump(mode="json")).decode() != raw
        ):
            raise ValueError("追加原件的规范格式或哈希不一致。")
        return item
    except (ValueError, TypeError):
        raise mismatch("calendar_payload_invalid") from None


def fetches(
    db: sqlite3.Connection, source_id: str, artifacts: ArtifactStore
) -> tuple[CalendarFetch, ...]:
    rows = cast(
        list[tuple[str, str, str, str, str]],
        db.execute(
            "SELECT fetch_id,source_id,received_at,payload_json,payload_sha256 "
            "FROM calendar_fetches "
            "WHERE source_id=? ORDER BY received_at,fetch_id",
            (source_id,),
        ).fetchall(),
    )
    result: list[CalendarFetch] = []
    for identity, source, received, raw, sha in rows:
        item = decoded(CalendarFetch, raw, sha)
        if (identity, source, received) != (
            item.fetch_id,
            item.source.source_id,
            item.received_at.isoformat(),
        ):
            raise mismatch("calendar_fetch_metadata_invalid")
        verify_fetch(item, artifacts)
        result.append(item)
    return tuple(result)


def revisions(db: sqlite3.Connection, event_id: str) -> tuple[EventRevision, ...]:
    rows = cast(
        list[RevisionRow],
        db.execute(
            "SELECT event_id,version,known_at,payload_json,payload_sha256,"
            "previous_hash,revision_hash "
            "FROM events WHERE event_id=? ORDER BY version",
            (event_id,),
        ).fetchall(),
    )
    result: list[EventRevision] = []
    previous = EMPTY_HASH
    for index, (identity, version, known, raw, sha, prior, revision_hash) in enumerate(rows, 1):
        item = decoded(EventRevision, raw, sha)
        if (
            (identity, version, known, prior, revision_hash)
            != (
                item.event_id,
                item.version,
                item.first_known_at.isoformat(),
                item.previous_hash,
                item.revision_hash,
            )
            or version != index
            or prior != previous
        ):
            raise mismatch("calendar_revision_chain_invalid")
        result.append(item)
        previous = item.revision_hash
    return tuple(result)


def views(
    db: sqlite3.Connection, event_id: str, artifacts: ArtifactStore
) -> tuple[CalendarEventView, ...]:
    versions = {item.version: item for item in revisions(db, event_id)}
    rows = cast(
        list[ObservationRow],
        db.execute(
            """SELECT
event_id,sequence,version,observation_id,fetch_id,known_at,payload_json,payload_sha256,"""
            "previous_hash,prefix_hash FROM event_observations WHERE event_id=? ORDER BY sequence",
            (event_id,),
        ).fetchall(),
    )
    result: list[CalendarEventView] = []
    previous, used = EMPTY_HASH, set[int]()
    for index, row in enumerate(rows):
        identity, sequence, version, observation_id, fetch_id, known, raw, sha, prior, prefix = row
        item = decoded(CalendarObservation, raw, sha)
        revision = versions.get(version)
        if (
            revision is None
            or revision.schedule != item.parsed.schedule
            or (identity, sequence, observation_id, known, prior)
            != (
                item.parsed.schedule.event_id,
                index,
                item.observation_id,
                item.known_at.isoformat(),
                previous,
            )
            or prefix != digest([prior, observation_id, revision.revision_hash, fetch_id])
        ):
            raise mismatch("calendar_observation_chain_invalid")
        fetch = _fetch_for_observation(db, fetch_id, item, artifacts)
        verify_observation(item, artifacts)
        if version not in used and revision.first_known_at != item.known_at:
            raise mismatch("calendar_revision_first_known_invalid")
        used.add(version)
        result.append(CalendarEventView(revision=revision, observation=item, fetch=fetch))
        previous = prefix
    if set(versions) != used:
        raise mismatch("calendar_orphan_revision")
    return tuple(result)


def _fetch_for_observation(
    db: sqlite3.Connection,
    fetch_id: str,
    item: CalendarObservation,
    artifacts: ArtifactStore,
) -> CalendarFetch:
    found = [
        fetch
        for fetch in fetches(db, item.source.source_id, artifacts)
        if fetch.fetch_id == fetch_id
    ]
    if len(found) != 1:
        raise mismatch("calendar_fetch_missing")
    fetch = found[0]
    if (
        not fetch.complete
        or fetch.source != item.source
        or fetch.received_at != item.received_at
        or fetch.artifact_observation_id != item.artifact_observation_id
    ):
        raise mismatch("calendar_observation_fetch_invalid")
    return fetch
