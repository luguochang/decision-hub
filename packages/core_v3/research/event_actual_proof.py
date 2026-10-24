"""确切 Actual 观察集合的恢复，不重新寻找最新来源或改写初次快照。"""

from packages.core_v3.feature_store.release_query import verify_actual_source
from packages.core_v3.forecast.event_scenario_models import ActualSnapshot, PreEventFreeze
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.event_input_proof import (
    EventReference,
    failure,
    observation_ref,
    read_model,
)


def load_actual_snapshot(
    ref: EventReference, pre: PreEventFreeze, artifacts: ArtifactStore
) -> ActualSnapshot:
    try:
        snapshot = read_model(ref, "actual", ActualSnapshot, artifacts)
        current = snapshot
        seen = {ref.artifact_observation_id}
        while True:
            _verify(current, pre, artifacts)
            parent_id = current.previous_snapshot_id
            if parent_id is None:
                return snapshot
            if parent_id in seen:
                raise failure("actual_revision_cycle")
            seen.add(parent_id)
            parent = read_model(
                observation_ref(parent_id, "actual", artifacts), "actual", ActualSnapshot, artifacts
            )
            if parent.post_as_of >= current.post_as_of or parent.post_run_id == current.post_run_id:
                raise failure("actual_revision_not_an_earlier_run")
            current = parent
    except (ValueError, TypeError):
        raise failure("actual_snapshot_invalid") from None


def _verify(snapshot: ActualSnapshot, pre: PreEventFreeze, artifacts: ArtifactStore) -> None:
    if (
        snapshot.pre_freeze_sha256 != pre.sha256
        or snapshot.post_run_id == pre.pre_run_id
        or snapshot.post_as_of <= pre.archive_written_at
        or snapshot.archive_written_at < snapshot.post_as_of
    ):
        raise failure("actual_snapshot_identity_invalid")
    mappings = {metric.mapping.identity.metric_id: metric.mapping for metric in pre.metrics}
    for value in snapshot.actuals:
        mapping = mappings.get(value.identity.metric_id)
        if mapping is None or value.known_at >= snapshot.post_as_of:
            raise failure("actual_snapshot_cutoff_invalid")
        verify_actual_source(value, mapping, artifacts)
