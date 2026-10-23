"""同一物理发布按语义版本和收取观察分层，历史时点不追新日历。"""

import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.events.query import upcoming_events
from tests.v3.events.test_events_support import environment, ingest
from tests.v3.feature_store.test_calendar_support import AT, FED_HTML


def test_identical_receipts_do_not_create_fake_semantic_revisions(tmp_path: Path) -> None:
    artifacts, store, spec = environment(tmp_path)
    first = ingest(artifacts, store, spec, AT + timedelta(seconds=1))
    second = ingest(artifacts, store, spec, AT + timedelta(seconds=2))
    assert first[2][0] == second[2][0]
    assert len(store.observations(first[2][0].event_id)) == 2
    assert store.record_fetch(first[0], first[1]) == first[2]
    assert len(store.observations(first[2][0].event_id)) == 2


def test_reschedule_is_same_identity_append_and_strict_asof_keeps_prior(tmp_path: Path) -> None:
    artifacts, store, spec = environment(tmp_path)
    first = ingest(artifacts, store, spec, AT + timedelta(seconds=1))
    changed = FED_HTML.replace(b"<p>28</p>", b"<p>29</p>")
    second = ingest(artifacts, store, spec, AT + timedelta(seconds=2), changed)
    event_id = first[2][0].event_id
    assert second[2][0].version == 2 and second[2][0].event_id == event_id
    assert second[2][0].previous_hash == first[2][0].revision_hash
    old = store.read_as_of(event_id, AT + timedelta(seconds=2))
    new = store.read_as_of(event_id, AT + timedelta(seconds=3))
    assert old is not None and new is not None
    assert old.revision.version == 1 and old.schedule.local_date.day == 28
    assert new.revision.version == 2 and new.schedule.local_date.day == 29
    assert store.read_as_of(event_id, AT + timedelta(seconds=1)) is None
    assert (
        len(
            upcoming_events(
                store,
                as_of=AT + timedelta(seconds=3),
                preparation_start=AT,
                preparation_end=AT + timedelta(days=10),
                families=("FOMC",),
            )
        )
        == 2
    )


def test_interpretation_policy_cannot_backdate_source_information(tmp_path: Path) -> None:
    artifacts, store, spec = environment(tmp_path)
    spec = spec.model_copy(update={"configured_at": AT + timedelta(hours=1)})
    _, _, revisions = ingest(artifacts, store, spec, AT)
    event_id = revisions[0].event_id
    assert store.read_as_of(event_id, AT + timedelta(minutes=30)) is None
    assert store.read_as_of(event_id, AT + timedelta(hours=1)) is None
    assert store.read_as_of(event_id, AT + timedelta(hours=2)) is not None


@pytest.mark.parametrize("table", ["events", "event_observations", "calendar_fetches"])
@pytest.mark.parametrize("operation", ["UPDATE", "DELETE", "REPLACE"])
def test_sql_cannot_overwrite_any_calendar_proof(
    tmp_path: Path, table: str, operation: str
) -> None:
    artifacts, store, spec = environment(tmp_path)
    ingest(artifacts, store, spec, AT + timedelta(seconds=1))
    with sqlite3.connect(store.db_path) as connection:
        before = connection.execute(f"SELECT * FROM {table}").fetchall()
        with pytest.raises(sqlite3.IntegrityError):
            if operation == "UPDATE":
                connection.execute(f"UPDATE {table} SET payload_json=payload_json")
            elif operation == "DELETE":
                connection.execute(f"DELETE FROM {table}")
            else:
                connection.execute(f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}")
        assert connection.execute(f"SELECT * FROM {table}").fetchall() == before


def test_metadata_or_raw_artifact_tamper_is_not_accepted(tmp_path: Path) -> None:
    artifacts, store, spec = environment(tmp_path)
    fetch, _, revisions = ingest(artifacts, store, spec, AT + timedelta(seconds=1))
    assert fetch.response_sha256 is not None
    (artifacts.directory / fetch.response_sha256).write_bytes(b"changed")
    with pytest.raises(CoreError) as caught:
        store.read_as_of(revisions[0].event_id, AT + timedelta(seconds=2))
    assert caught.value.code == ErrorCode.REPLAY_MISMATCH
