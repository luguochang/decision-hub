from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TypedDict
from uuid import uuid4

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.models import MonitorSpec
from packages.core_v3.monitoring.records import ConditionEvaluation, ObservationReference
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.research.artifacts import ArtifactStore

from .test_models import manual_spec

NOW = datetime(2026, 1, 1, tzinfo=UTC)


class RecordArguments(TypedDict):
    revision: int
    generation: int
    tick_at: datetime
    evaluation: ConditionEvaluation


def environment(tmp_path: Path) -> tuple[MonitorStore, str, tuple[ObservationReference, ...]]:
    artifacts = ArtifactStore(tmp_path / "checks.sqlite3", tmp_path / "artifacts")
    store = MonitorStore(artifacts.db_path, artifacts=artifacts, clock=lambda: NOW)
    monitor_id = str(uuid4())
    spec = MonitorSpec.model_validate(
        {
            **manual_spec(),
            "notifications": (
                {"channel": "webhook", "profile_id": "local", "profile_revision": 1},
            ),
        }
    )
    store.create(monitor_id, spec, command_id=str(uuid4()))
    store.clock = lambda: NOW + timedelta(minutes=2)
    refs = tuple(
        ObservationReference.from_observation(
            artifacts.put(
                str(price).encode(),
                source_id="synthetic-price",
                source_uri="https://example.test/price",
                known_at=NOW + timedelta(seconds=i * 60 + 1),
                media_type="text/plain",
            ),
            event_at=NOW + timedelta(seconds=i * 60),
        )
        for i, price in enumerate((81000, 79000))
    )
    return store, monitor_id, refs


def assessment(
    refs: tuple[ObservationReference, ...], result: str = "match"
) -> ConditionEvaluation:
    return ConditionEvaluation.model_validate(
        {
            "result": result,
            "checked_at": NOW + timedelta(minutes=2),
            "observations": refs,
            "evaluation_version": "synthetic_external_evaluator",
            "reason": "source_unavailable" if result == "unknown" else None,
        }
    )


def test_matching_crossing_commits_one_trigger_two_actions_and_reopens(tmp_path: Path) -> None:
    store, monitor_id, refs = environment(tmp_path)
    kwargs: RecordArguments = {
        "revision": 1,
        "generation": 1,
        "tick_at": NOW + timedelta(minutes=1),
        "evaluation": assessment(refs),
    }
    first = store.record_check(monitor_id, **kwargs)
    assert first.trigger is not None and first.trigger.followup_request_id is not None
    assert store.record_check(monitor_id, **kwargs) == first
    view = store.get(monitor_id)
    assert view is not None and view.status == "triggered"
    assert len(store.pending_actions()) == 2
    assert len(store.read_logs(monitor_id)) == 1
    reopened = MonitorStore(store.db_path, artifacts=store.artifacts, clock=lambda: NOW)
    assert reopened.pending_actions() == store.pending_actions()
    with pytest.raises(CoreError):
        store.record_check(
            monitor_id,
            revision=1,
            generation=2,
            tick_at=NOW + timedelta(minutes=2),
            evaluation=assessment(refs),
        )


@pytest.mark.parametrize("result", ["no_match", "unknown"])
def test_no_match_or_unknown_never_creates_trigger(tmp_path: Path, result: str) -> None:
    store, monitor_id, refs = environment(tmp_path)
    saved = store.record_check(
        monitor_id,
        revision=1,
        generation=1,
        tick_at=NOW + timedelta(minutes=1),
        evaluation=assessment(refs, result),
    )
    assert saved.trigger is None and store.pending_actions() == ()
    view = store.get(monitor_id)
    assert view is not None and view.status == "active"


def test_single_observation_is_not_a_crossing_and_disabled_old_revision_cannot_fire(
    tmp_path: Path,
) -> None:
    store, monitor_id, refs = environment(tmp_path)
    with pytest.raises(CoreError):
        store.record_check(
            monitor_id,
            revision=1,
            generation=1,
            tick_at=NOW + timedelta(minutes=1),
            evaluation=assessment(refs[:1]),
        )
    store.disable(monitor_id, expected_revision=1, expected_generation=1, command_id=str(uuid4()))
    with pytest.raises(CoreError):
        store.record_check(
            monitor_id,
            revision=1,
            generation=1,
            tick_at=NOW + timedelta(minutes=1),
            evaluation=assessment(refs),
        )
    assert store.read_logs(monitor_id) == () and store.pending_actions() == ()


def test_external_evaluation_cannot_claim_a_future_check_clock(tmp_path: Path) -> None:
    store, monitor_id, refs = environment(tmp_path)
    store.clock = lambda: NOW + timedelta(minutes=1)
    with pytest.raises(CoreError):
        store.record_check(
            monitor_id,
            revision=1,
            generation=1,
            tick_at=NOW + timedelta(minutes=1),
            evaluation=assessment(refs),
        )
