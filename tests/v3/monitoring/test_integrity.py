import sqlite3
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.models import MonitorSpec

from .test_checks import NOW, assessment, environment
from .test_models import manual_spec
from .test_storage import make_store


@pytest.mark.parametrize("field", ["revision", "generation"])
def test_cas_coordinates_are_strict_integers(tmp_path: Path, field: str) -> None:
    store = make_store(tmp_path)
    monitor_id = str(uuid4())
    spec = MonitorSpec.model_validate(manual_spec())
    store.create(monitor_id, spec, command_id=str(uuid4()))
    coordinates = {"expected_revision": 1, "expected_generation": 1}
    coordinates["expected_" + field] = True
    with pytest.raises(CoreError):
        store.revise(monitor_id, spec, command_id=str(uuid4()), **coordinates)


def test_outbox_failure_rolls_back_log_trigger_and_first_notification(tmp_path: Path) -> None:
    store, monitor_id, refs = environment(tmp_path)
    with sqlite3.connect(store.db_path) as db:
        db.execute("""CREATE TRIGGER synthetic_fail BEFORE INSERT ON monitor_outbox
            WHEN NEW.kind='followup' BEGIN SELECT RAISE(ABORT,'synthetic_failure'); END""")
    with pytest.raises(CoreError):
        store.record_check(
            monitor_id,
            revision=1,
            generation=1,
            tick_at=NOW + timedelta(minutes=1),
            evaluation=assessment(refs),
        )
    with sqlite3.connect(store.db_path) as db:
        for table in (
            "condition_logs",
            "monitor_triggers",
            "monitor_outbox",
            "monitor_outbox_events",
        ):
            assert db.execute("SELECT count(*) FROM " + table).fetchone()[0] == 0
        db.execute("DROP TRIGGER synthetic_fail")
    view = store.get(monitor_id)
    assert view is not None and view.generation == 1
    assert (
        store.record_check(
            monitor_id,
            revision=1,
            generation=1,
            tick_at=NOW + timedelta(minutes=1),
            evaluation=assessment(refs),
        ).trigger
        is not None
    )


def test_sql_immutable_facts_reject_update_delete_and_replace(tmp_path: Path) -> None:
    store, monitor_id, refs = environment(tmp_path)
    store.record_check(
        monitor_id,
        revision=1,
        generation=1,
        tick_at=NOW + timedelta(minutes=1),
        evaluation=assessment(refs),
    )
    with sqlite3.connect(store.db_path) as db:
        for table in (
            "monitor_revisions",
            "condition_logs",
            "monitor_triggers",
            "monitor_outbox",
            "monitor_outbox_events",
        ):
            for sql in (
                f"UPDATE {table} SET body_json=body_json",
                f"DELETE FROM {table}",
                f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}",
            ):
                with pytest.raises(sqlite3.IntegrityError):
                    db.execute(sql)
    assert len(store.read_logs(monitor_id)) == 1
