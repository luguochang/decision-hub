"""事前冻结必须有真正已经发生的 cutoff，恢复只消费确切原件。"""

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.research.event_freeze import (
    EventInputFreezer,
    archive_configuration,
    load_pre_event,
)
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.state_machine import ResearchStage, ResearchStore
from tests.v3.events.test_surprise_support import AT, CUTOFF, SCHEDULED, context, inputs, seed


def test_real_archive_time_is_not_backdated_and_restoration_never_queries_latest(
    tmp_path: Path,
) -> None:
    features, artifacts, events, mapping, policy, event_id = inputs(tmp_path)
    original = seed(features, artifacts)
    policy_ref = archive_configuration(policy, artifacts, clock=lambda: AT + timedelta(minutes=2))
    map_ref = archive_configuration(mapping, artifacts, clock=lambda: AT + timedelta(minutes=2))
    ctx = context(artifacts.db_path)
    written = CUTOFF + timedelta(seconds=1)
    freezer = EventInputFreezer(
        features,
        artifacts,
        events,
        ExecutionStore(ResearchStore(artifacts.db_path)),
        clock=lambda: written,
    )
    ref = freezer.freeze_pre_event(
        ctx, event_id=event_id, policy_ref=policy_ref, mapping_refs=(map_ref,)
    )
    frozen = load_pre_event(ref, artifacts)
    assert frozen.archive_written_at == written and frozen.cutoff == CUTOFF
    assert frozen.metrics[0].consensus == original
    archive = artifacts.get_observation(ref.artifact_observation_id)
    assert archive is not None and archive.known_at == written > CUTOFF
    seed(features, artifacts, known=CUTOFF - timedelta(seconds=1), forecast="7.0%")
    features.close()
    assert load_pre_event(ref, artifacts) == frozen
    assert (
        freezer.freeze_pre_event(
            ctx, event_id=event_id, policy_ref=policy_ref, mapping_refs=(map_ref,)
        )
        == ref
    )


@pytest.mark.parametrize(
    "damage", ["future_cutoff", "release_equal", "late_policy", "late_mapping", "completed_owner"]
)
def test_invalid_pre_freeze_rejected_before_put(tmp_path: Path, damage: str) -> None:
    features, artifacts, events, mapping, policy, event_id = inputs(tmp_path)
    seed(features, artifacts)
    policy_ref = archive_configuration(
        policy, artifacts, clock=lambda: CUTOFF if damage == "late_policy" else AT
    )
    map_ref = archive_configuration(
        mapping, artifacts, clock=lambda: CUTOFF if damage == "late_mapping" else AT
    )
    ctx = context(artifacts.db_path)
    written = (
        CUTOFF - timedelta(seconds=1)
        if damage == "future_cutoff"
        else SCHEDULED
        if damage == "release_equal"
        else CUTOFF
    )
    if damage == "completed_owner":
        ExecutionStore(ResearchStore(artifacts.db_path)).complete(
            ctx.attempt_id, ResearchStage.EVIDENCE, {}, ctx.run.version
        )
    before = set(artifacts.directory.iterdir())
    with pytest.raises(CoreError):
        EventInputFreezer(
            features,
            artifacts,
            events,
            ExecutionStore(ResearchStore(artifacts.db_path)),
            clock=lambda: written,
        ).freeze_pre_event(ctx, event_id=event_id, policy_ref=policy_ref, mapping_refs=(map_ref,))
    assert set(artifacts.directory.iterdir()) == before and ctx.run.checkpoint == {}


@pytest.mark.parametrize("clock_values", [(CUTOFF, SCHEDULED), (CUTOFF, CUTOFF, SCHEDULED)])
def test_freeze_crossing_release_during_reads_is_rejected_before_put(
    tmp_path: Path, clock_values: tuple[datetime, ...]
) -> None:
    features, artifacts, events, mapping, policy, event_id = inputs(tmp_path)
    seed(features, artifacts)
    p = archive_configuration(policy, artifacts, clock=lambda: AT)
    m = archive_configuration(mapping, artifacts, clock=lambda: AT)
    clock = iter(clock_values).__next__
    owner = context(artifacts.db_path)
    before = set(artifacts.directory.iterdir())
    with pytest.raises(CoreError):
        EventInputFreezer(
            features,
            artifacts,
            events,
            ExecutionStore(ResearchStore(artifacts.db_path)),
            clock=clock,
        ).freeze_pre_event(owner, event_id=event_id, policy_ref=p, mapping_refs=(m,))
    assert set(artifacts.directory.iterdir()) == before


def test_restore_rejects_a_different_declared_configuration_hash(tmp_path: Path) -> None:
    features, artifacts, events, mapping, policy, event_id = inputs(tmp_path)
    seed(features, artifacts)
    p = archive_configuration(policy, artifacts, clock=lambda: AT)
    m = archive_configuration(mapping, artifacts, clock=lambda: AT)
    owner = context(artifacts.db_path)
    freezer = EventInputFreezer(
        features,
        artifacts,
        events,
        ExecutionStore(ResearchStore(artifacts.db_path)),
        clock=lambda: CUTOFF,
    )
    freezer.freeze_pre_event(owner, event_id=event_id, policy_ref=p, mapping_refs=(m,))
    with pytest.raises(CoreError):
        freezer.freeze_pre_event(
            owner,
            event_id=event_id,
            policy_ref=p.model_copy(update={"sha256": "0" * 64}),
            mapping_refs=(m,),
        )


def test_freeze_crossing_release_during_put_keeps_orphan_without_checkpoint(
    tmp_path: Path,
) -> None:
    features, artifacts, events, mapping, policy, event_id = inputs(tmp_path)
    seed(features, artifacts)
    p = archive_configuration(policy, artifacts, clock=lambda: AT)
    m = archive_configuration(mapping, artifacts, clock=lambda: AT)
    owner = context(artifacts.db_path)
    clock = iter((CUTOFF, CUTOFF, CUTOFF, SCHEDULED)).__next__
    before = set(artifacts.directory.iterdir())
    with pytest.raises(CoreError) as rejected:
        EventInputFreezer(
            features,
            artifacts,
            events,
            ExecutionStore(ResearchStore(artifacts.db_path)),
            clock=clock,
        ).freeze_pre_event(owner, event_id=event_id, policy_ref=p, mapping_refs=(m,))
    assert rejected.value.context["reason"] == "pre_freeze_crossed_release_deadline"
    assert set(artifacts.directory.iterdir()) > before
    assert owner.run.checkpoint == {}
