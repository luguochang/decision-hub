"""BEGIN IMMEDIATE 原子追加抓取事实、语义版本和观察；没有网络事务。"""

import hashlib
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import cast

from packages.core_v3.events import read
from packages.core_v3.events.models import EMPTY_HASH, CalendarEventView, EventRevision
from packages.core_v3.events.proof import mismatch, verify_fetch, verify_observation
from packages.core_v3.events.schema import SCHEMA_STATEMENTS
from packages.core_v3.feature_store.calendar_models import CalendarFetch, CalendarObservation
from packages.core_v3.feature_store.consensus_models import canonical, digest, utc
from packages.core_v3.research.artifacts import ArtifactStore


def connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys=ON")
    return db


class EventStore:
    def __init__(self, db_path: Path, artifacts: ArtifactStore) -> None:
        self.db_path, self.artifacts = db_path.resolve(), artifacts
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(connect(self.db_path)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            for statement in SCHEMA_STATEMENTS:
                db.execute(statement)

    def record_fetch(
        self,
        fetch: CalendarFetch,
        observations: Sequence[CalendarObservation] = (),
    ) -> tuple[EventRevision, ...]:
        checked = CalendarFetch.model_validate(fetch.model_dump(mode="python", warnings="error"))
        verify_fetch(checked, self.artifacts)
        expected = (
            {b.release_key for b in checked.source.bindings} if checked.complete else set[str]()
        )
        if {o.parsed.schedule.binding.release_key for o in observations} != expected or len(
            observations
        ) != len(expected):
            raise mismatch("calendar_fetch_coverage_incomplete")
        for item in observations:
            if (
                item.source != checked.source
                or item.received_at != checked.received_at
                or item.artifact_observation_id != checked.artifact_observation_id
            ):
                raise mismatch("calendar_fetch_observation_mismatch")
            verify_observation(item, self.artifacts)
        try:
            with closing(connect(self.db_path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                self._save_fetch(db, checked)
                return tuple(self._append(db, item, checked.fetch_id) for item in observations)
        except sqlite3.IntegrityError:
            raise mismatch("calendar_append_rejected") from None

    def _save_fetch(self, db: sqlite3.Connection, fetch: CalendarFetch) -> None:
        raw = canonical(fetch.model_dump(mode="json")).decode()
        existing = db.execute(
            "SELECT payload_json FROM calendar_fetches WHERE fetch_id=?", (fetch.fetch_id,)
        ).fetchone()
        if existing is not None:
            if existing[0] != raw:
                raise mismatch("calendar_fetch_collision")
            return
        db.execute(
            "INSERT INTO calendar_fetches VALUES (?,?,?,?,?)",
            (
                fetch.fetch_id,
                fetch.source.source_id,
                fetch.received_at.isoformat(),
                raw,
                hashlib.sha256(raw.encode()).hexdigest(),
            ),
        )

    def _append(
        self, db: sqlite3.Connection, item: CalendarObservation, fetch_id: str
    ) -> EventRevision:
        event_id = item.parsed.schedule.event_id
        prior = read.views(db, event_id, self.artifacts)
        for view in prior:
            if view.observation.observation_id == item.observation_id:
                return view.revision
        if prior and item.received_at <= prior[-1].observation.received_at:
            raise mismatch("calendar_receipt_order_conflict")
        revision = prior[-1].revision if prior else None
        if revision is None or revision.schedule != item.parsed.schedule:
            if revision and item.known_at < revision.first_known_at:
                raise mismatch("calendar_known_order_conflict")
            revision = EventRevision(
                version=1 if revision is None else revision.version + 1,
                schedule=item.parsed.schedule,
                first_known_at=item.known_at,
                previous_hash=EMPTY_HASH if revision is None else revision.revision_hash,
            )
            raw = canonical(revision.model_dump(mode="json")).decode()
            db.execute(
                "INSERT INTO events VALUES (?,?,?,?,?,?,?)",
                (
                    event_id,
                    revision.version,
                    revision.first_known_at.isoformat(),
                    raw,
                    hashlib.sha256(raw.encode()).hexdigest(),
                    revision.previous_hash,
                    revision.revision_hash,
                ),
            )
        last = db.execute(
            "SELECT prefix_hash FROM event_observations "
            "WHERE event_id=? ORDER BY sequence DESC LIMIT 1",
            (event_id,),
        ).fetchone()
        previous = EMPTY_HASH if last is None else str(last[0])
        raw = canonical(item.model_dump(mode="json")).decode()
        db.execute(
            "INSERT INTO event_observations VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                event_id,
                len(prior),
                revision.version,
                item.observation_id,
                fetch_id,
                item.known_at.isoformat(),
                raw,
                hashlib.sha256(raw.encode()).hexdigest(),
                previous,
                digest([previous, item.observation_id, revision.revision_hash, fetch_id]),
            ),
        )
        return revision

    def observations(self, event_id: str) -> tuple[CalendarEventView, ...]:
        with closing(connect(self.db_path)) as db, db:
            db.execute("BEGIN")
            return read.views(db, event_id, self.artifacts)

    def read_as_of(self, event_id: str, as_of: datetime) -> CalendarEventView | None:
        cutoff = utc(as_of)
        eligible = [
            view for view in self.observations(event_id) if view.observation.known_at < cutoff
        ]
        return eligible[-1] if eligible else None

    def fetches(self, source_id: str) -> tuple[CalendarFetch, ...]:
        with closing(connect(self.db_path)) as db, db:
            db.execute("BEGIN")
            return read.fetches(db, source_id, self.artifacts)

    def event_ids(self) -> tuple[str, ...]:
        with closing(connect(self.db_path)) as db:
            rows = cast(
                list[tuple[str]],
                db.execute("SELECT DISTINCT event_id FROM events ORDER BY event_id").fetchall(),
            )
            return tuple(row[0] for row in rows)
