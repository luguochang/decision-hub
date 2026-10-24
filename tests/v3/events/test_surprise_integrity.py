"""公开恢复不能只信成功 JSON，重跑和并发不能制造第二份事实。"""

import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.research.event_actual_proof import load_actual_snapshot
from packages.core_v3.research.event_assessment import assess_event, load_assessment
from packages.core_v3.research.event_input_proof import archive_model, load_pre_event
from tests.v3.events.test_surprise_assessment import setup_case
from tests.v3.events.test_surprise_support import SCHEDULED, context, seed


def completed(tmp_path: Path):
    features, artifacts, freezer, pre = setup_case(tmp_path)
    received = SCHEDULED + timedelta(seconds=20)
    seed(features, artifacts, actual="2.3%", known=received)
    post = context(artifacts.db_path, received + timedelta(seconds=1), "synthetic-post")
    freezer.clock = lambda: received + timedelta(seconds=2)
    snapshot = freezer.freeze_actual(post, pre)
    result = assess_event(pre, snapshot, artifacts, features, clock=freezer.clock)
    return features, artifacts, pre, snapshot, result, received


def test_reloader_recomputes_facts_instead_of_trusting_valid_but_forged_json(
    tmp_path: Path,
) -> None:
    _, artifacts, _, _, ref, _ = completed(tmp_path)
    result = load_assessment(ref, artifacts)
    altered_metric = result.comparison.metrics[0].model_copy(update={"difference": "99"})
    altered = result.model_copy(
        update={"comparison": result.comparison.model_copy(update={"metrics": (altered_metric,)})}
    )
    forged = archive_model(altered, "assessment", artifacts, result.bulletin_persisted_at)
    with pytest.raises(CoreError):
        load_assessment(forged, artifacts)


def test_later_retry_reuses_the_original_durable_result(tmp_path: Path) -> None:
    features, artifacts, pre, snapshot, first, received = completed(tmp_path)
    second = assess_event(
        pre, snapshot, artifacts, features, clock=lambda: received + timedelta(hours=1)
    )
    assert second == first


def test_feature_commit_failure_never_returns_a_success(tmp_path: Path) -> None:
    features, artifacts, freezer, pre = setup_case(tmp_path)
    received = SCHEDULED + timedelta(seconds=20)
    seed(features, artifacts, actual="2.3%", known=received)
    post = context(artifacts.db_path, received + timedelta(seconds=1), "synthetic-post")
    freezer.clock = lambda: received + timedelta(seconds=2)
    snapshot = freezer.freeze_actual(post, pre)
    with sqlite3.connect(artifacts.db_path) as db:
        db.execute(
            "CREATE TRIGGER synthetic_reject_event_features BEFORE INSERT ON features "
            "WHEN NEW.feature_type LIKE 'event_scenario_%' "
            "BEGIN SELECT RAISE(ABORT,'synthetic_failure'); END"
        )
    with pytest.raises((CoreError, sqlite3.IntegrityError)):
        assess_event(pre, snapshot, artifacts, features, clock=freezer.clock)
    assert (
        features.get_features_as_of(
            "MACRO:US", received + timedelta(hours=2), ["event_scenario_assessment"]
        )
        == []
    )


def test_revision_parent_must_be_a_valid_earlier_actual_snapshot(tmp_path: Path) -> None:
    _, artifacts, pre_ref, actual_ref, _, _ = completed(tmp_path)
    pre = load_pre_event(pre_ref, artifacts)
    actual = load_actual_snapshot(actual_ref, pre, artifacts)
    forged = archive_model(
        actual.model_copy(update={"previous_snapshot_id": pre_ref.artifact_observation_id}),
        "actual",
        artifacts,
        actual.archive_written_at,
    )
    with pytest.raises(CoreError):
        load_actual_snapshot(forged, pre, artifacts)


def test_actual_restore_does_not_ignore_a_newly_declared_parent(tmp_path: Path) -> None:
    features, artifacts, freezer, pre = setup_case(tmp_path)
    received = SCHEDULED + timedelta(seconds=20)
    seed(features, artifacts, actual="2.3%", known=received)
    post = context(artifacts.db_path, received + timedelta(seconds=1), "synthetic-post")
    freezer.clock = lambda: received + timedelta(seconds=2)
    freezer.freeze_actual(post, pre)
    with pytest.raises(CoreError):
        freezer.freeze_actual(post, pre, previous_snapshot=pre)
