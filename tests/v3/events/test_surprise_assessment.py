"""新 actual 进入新 Run，已冻结比较与派生原件的真实时钟分别保存。"""

from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.research.event_assessment import assess_event, load_assessment
from packages.core_v3.research.event_freeze import EventInputFreezer, archive_configuration
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.state_machine import ResearchStore
from tests.v3.events.test_surprise_support import AT, CUTOFF, SCHEDULED, context, inputs, seed


def setup_case(tmp_path: Path):
    features, artifacts, events, mapping, policy, event_id = inputs(tmp_path)
    seed(features, artifacts)
    p = archive_configuration(policy, artifacts, clock=lambda: AT)
    m = archive_configuration(mapping, artifacts, clock=lambda: AT)
    ctx = context(artifacts.db_path)
    executor = ExecutionStore(ResearchStore(artifacts.db_path))
    freezer = EventInputFreezer(features, artifacts, events, executor, clock=lambda: CUTOFF)
    pre = freezer.freeze_pre_event(ctx, event_id=event_id, policy_ref=p, mapping_refs=(m,))
    return features, artifacts, freezer, pre


def test_post_run_archive_replay_and_missing_publication_clock_are_truthful(tmp_path: Path) -> None:
    features, artifacts, freezer, pre = setup_case(tmp_path)
    received = SCHEDULED + timedelta(seconds=20)
    actual = seed(features, artifacts, actual="2.3%", known=received)
    post = context(artifacts.db_path, received + timedelta(seconds=1), "synthetic-post")
    written = received + timedelta(seconds=2)
    freezer.clock = lambda: written
    snapshot = freezer.freeze_actual(post, pre)
    result_ref = assess_event(pre, snapshot, artifacts, features, clock=lambda: written)
    result = load_assessment(result_ref, artifacts)
    assert result.comparison.metrics[0].difference == "0.3"
    assert result.comparison.metrics[0].actual_observation_id == actual.artifact_observation_id
    assert result.comparison.status == "complete"
    assert result.latency_upper_seconds is None and result.within_five_minutes is None
    assert result.bulletin_persisted_at == written > post.run.as_of
    features.close()
    assert load_assessment(result_ref, artifacts) == result
    assert freezer.freeze_actual(post, pre) == snapshot


@pytest.mark.parametrize("damage", ["same_run", "equal_actual", "future_actual"])
def test_actual_cannot_be_backfilled_into_pre_run_or_consume_future_receipt(
    tmp_path: Path, damage: str
) -> None:
    features, artifacts, freezer, pre = setup_case(tmp_path)
    received = SCHEDULED + timedelta(seconds=20)
    seed(features, artifacts, actual="2.3%", known=received)
    post = context(artifacts.db_path, received + timedelta(seconds=1), "synthetic-post")
    if damage == "same_run":
        post = context(artifacts.db_path, CUTOFF, "synthetic-other-pre")
        from packages.core_v3.research.event_freeze import load_pre_event

        original = load_pre_event(pre, artifacts)
        from dataclasses import replace

        from packages.core_v3.research.runner_types import StageContext

        post = StageContext(
            freezer.executions, replace(post.run, run_id=original.pre_run_id), post.attempt_id
        )
    elif damage == "equal_actual":
        post = context(artifacts.db_path, received, "synthetic-equal-post")
    else:
        post = context(artifacts.db_path, received - timedelta(seconds=1), "synthetic-future-post")
    freezer.clock = lambda: received + timedelta(seconds=2)
    if damage == "same_run":
        with pytest.raises(CoreError):
            freezer.freeze_actual(post, pre)
    else:
        # 等号/未来观察不消费；缺 actual 必须不可判定，不能取成 0。
        ref = freezer.freeze_actual(post, pre)
        result = load_assessment(
            assess_event(pre, ref, artifacts, features, clock=freezer.clock), artifacts
        )
        assert result.comparison.covered == 0 and result.comparison.status == "unavailable"


def test_later_revision_does_not_rewrite_initial_snapshot_and_idempotent_assessment(
    tmp_path: Path,
) -> None:
    features, artifacts, freezer, pre = setup_case(tmp_path)
    received = SCHEDULED + timedelta(seconds=20)
    seed(features, artifacts, actual="2.3%", known=received)
    first = context(artifacts.db_path, received + timedelta(seconds=1), "synthetic-post")
    freezer.clock = lambda: received + timedelta(seconds=2)
    first_snapshot = freezer.freeze_actual(first, pre)
    first_result = assess_event(pre, first_snapshot, artifacts, features, clock=freezer.clock)
    assert (
        assess_event(pre, first_snapshot, artifacts, features, clock=freezer.clock) == first_result
    )
    seed(features, artifacts, actual="2.7%", known=received + timedelta(hours=1))
    revised = context(
        artifacts.db_path, received + timedelta(hours=1, seconds=1), "synthetic-revised"
    )
    freezer.clock = lambda: received + timedelta(hours=1, seconds=2)
    second_snapshot = freezer.freeze_actual(revised, pre, previous_snapshot=first_snapshot)
    second = assess_event(pre, second_snapshot, artifacts, features, clock=freezer.clock)
    assert load_assessment(first_result, artifacts).comparison.metrics[0].difference == "0.3"
    assert load_assessment(second, artifacts).comparison.metrics[0].difference == "0.7"
    assert load_assessment(second, artifacts).vintage == "current_observation"
