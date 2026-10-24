"""T403 原件引用的只读重建；派生归档时点不会伪装事实 cutoff。"""

from collections.abc import Callable
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.events.proof import verify_fetch, verify_observation
from packages.core_v3.feature_store.calendar_models import Sha256
from packages.core_v3.feature_store.consensus_models import canonical, digest, utc
from packages.core_v3.feature_store.consensus_query import verify_consensus_feature
from packages.core_v3.feature_store.release_models import MetricMapping, ReleaseModel
from packages.core_v3.feature_store.storage import Feature
from packages.core_v3.forecast.event_scenario_models import PreEventFreeze, ScenarioPolicy
from packages.core_v3.research.artifacts import ArtifactStore

type ReferenceKind = Literal["policy", "mapping", "pre", "actual", "facts", "assessment"]


class EventReference(ReleaseModel):
    kind: ReferenceKind
    artifact_observation_id: Sha256
    sha256: Sha256


def failure(reason: str) -> CoreError:
    return CoreError(ErrorCode.REPLAY_MISMATCH, "事件原件或冻结归属不一致。", reason=reason)


def archive_model(
    value: BaseModel,
    kind: ReferenceKind,
    artifacts: ArtifactStore,
    written_at: datetime,
) -> EventReference:
    body = value.model_dump(mode="json", warnings="error")
    sha = digest(body)
    original = artifacts.put(
        canonical(body),
        source_id=f"t403:{kind}:{sha}",
        source_uri=f"event-inputs://{kind}/{sha}",
        known_at=utc(written_at),
        media_type="application/json",
    )
    return EventReference(kind=kind, artifact_observation_id=original.observation_id, sha256=sha)


def read_model[T: BaseModel](
    ref: EventReference, kind: str, model: type[T], artifacts: ArtifactStore
) -> T:
    checked = EventReference.model_validate(ref.model_dump(mode="python", warnings="error"))
    raw = artifacts.get_observation(checked.artifact_observation_id)
    if (
        raw is None
        or checked.kind != kind
        or (
            raw.content_sha256 != checked.sha256
            or raw.media_type != "application/json"
            or raw.source_id != f"t403:{kind}:{checked.sha256}"
            or raw.source_uri != f"event-inputs://{kind}/{checked.sha256}"
        )
    ):
        raise failure("event_reference_invalid")
    value = model.model_validate_json(artifacts.read(raw.content_sha256))
    if canonical(value.model_dump(mode="json")) != artifacts.read(raw.content_sha256):
        raise failure("event_original_not_canonical")
    written = getattr(value, "archive_written_at", None)
    if written is not None and written != raw.known_at:
        raise failure("event_archive_clock_invalid")
    return value


def archive_configuration(
    value: ScenarioPolicy | MetricMapping,
    artifacts: ArtifactStore,
    *,
    clock: Callable[[], datetime],
) -> EventReference:
    checked = type(value).model_validate(value.model_dump(mode="python", warnings="error"))
    now = utc(clock())
    if checked.configured_at > now:
        raise failure("configuration_from_future")
    return archive_model(
        checked, "policy" if isinstance(checked, ScenarioPolicy) else "mapping", artifacts, now
    )


def read_configuration[T: ScenarioPolicy | MetricMapping](
    ref: EventReference,
    model: type[T],
    artifacts: ArtifactStore,
    cutoff: datetime,
) -> T:
    value = read_model(ref, "policy" if model is ScenarioPolicy else "mapping", model, artifacts)
    original = artifacts.get_observation(ref.artifact_observation_id)
    if original is None or not value.configured_at <= original.known_at < cutoff:
        raise failure("configuration_not_known_before_cutoff")
    if isinstance(value, MetricMapping):
        for identity in value.supporting_observation_ids:
            proof = artifacts.get_observation(identity)
            if proof is None or proof.known_at > original.known_at:
                raise failure("mapping_evidence_not_known")
            artifacts.read(proof.content_sha256)
    return value


def _calendar(pre: PreEventFreeze, artifacts: ArtifactStore) -> None:
    verify_fetch(pre.calendar.fetch, artifacts)
    verify_observation(pre.calendar.observation, artifacts)
    if (
        pre.calendar.revision.schedule != pre.calendar.observation.parsed.schedule
        or pre.calendar.observation.known_at >= pre.cutoff
        or pre.calendar.revision.first_known_at > pre.calendar.observation.known_at
        or not pre.calendar.fetch.complete
        or pre.calendar.fetch.source != pre.calendar.observation.source
        or pre.calendar.fetch.received_at != pre.calendar.observation.received_at
        or pre.calendar.fetch.artifact_observation_id
        != pre.calendar.observation.artifact_observation_id
    ):
        raise failure("pre_calendar_identity_invalid")


def verify_pre(pre: PreEventFreeze, artifacts: ArtifactStore) -> None:
    _calendar(pre, artifacts)
    policy = read_configuration(
        configuration_ref(pre.policy_observation_id, "policy", artifacts),
        ScenarioPolicy,
        artifacts,
        pre.cutoff,
    )
    if (
        policy != pre.policy
        or tuple(m.mapping.identity.metric_id for m in pre.metrics) != policy.required_metric_ids
    ):
        raise failure("pre_required_metrics_changed")
    for metric in pre.metrics:
        mapping = read_configuration(
            configuration_ref(metric.mapping_observation_id, "mapping", artifacts),
            MetricMapping,
            artifacts,
            pre.cutoff,
        )
        if (
            mapping != metric.mapping
            or mapping.identity.release_id != pre.calendar.schedule.event_id
            or mapping.identity.family != pre.calendar.schedule.binding.family
            or mapping.identity.metric_id not in pre.calendar.schedule.binding.metric_ids
        ):
            raise failure("pre_mapping_changed")
        item = metric.consensus
        if item is not None:
            rebuilt = verify_consensus_feature(
                Feature(
                    "economic_consensus",
                    "MACRO:US",
                    item.known_at,
                    item.model_dump(mode="json"),
                    item.source_id,
                ),
                artifacts,
            )
            if (
                rebuilt != item
                or item.known_at >= pre.cutoff
                or item.actual is not None
                or item.consensus is None
                or item.scheduled_at != pre.calendar.schedule.scheduled_at
                or item.event_id != mapping.provider_event_id
                or item.reference != mapping.provider_reference
                or item.reference_date != mapping.provider_reference_date
                or item.metric != mapping.metric
                or metric.reason is not None
            ):
                raise failure("pre_consensus_changed")
        elif metric.reason != "missing_consensus":
            raise failure("pre_missing_consensus_reason")


def configuration_ref(
    identity: str, kind: Literal["policy", "mapping"], artifacts: ArtifactStore
) -> EventReference:
    return observation_ref(identity, kind, artifacts)


def observation_ref(identity: str, kind: ReferenceKind, artifacts: ArtifactStore) -> EventReference:
    original = artifacts.get_observation(identity)
    if original is None:
        raise failure("configuration_original_missing")
    return EventReference(
        kind=kind, artifact_observation_id=identity, sha256=original.content_sha256
    )


def load_pre_event(ref: EventReference, artifacts: ArtifactStore) -> PreEventFreeze:
    try:
        value = read_model(ref, "pre", PreEventFreeze, artifacts)
        verify_pre(value, artifacts)
        return value
    except (ValueError, TypeError):
        raise failure("pre_freeze_invalid") from None
