"""先提交事实，再记录已提交观察时钟；未知公布时间不伪造五分钟通过。"""

from collections.abc import Callable
from datetime import datetime

from packages.core_v3.feature_store.consensus_models import canonical, digest, utc
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.event_scenario_models import (
    MetricInput,
    ScenarioAssessment,
    ScenarioFacts,
)
from packages.core_v3.forecast.event_surprise import compare_metrics
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.event_actual_proof import load_actual_snapshot
from packages.core_v3.research.event_assessment_store import register_fact
from packages.core_v3.research.event_input_proof import (
    EventReference,
    archive_model,
    failure,
    load_pre_event,
    observation_ref,
    read_model,
)


def _inputs(
    pre_ref: EventReference, actual_ref: EventReference, artifacts: ArtifactStore
) -> tuple[MetricInput, ...]:
    pre = load_pre_event(pre_ref, artifacts)
    actual = load_actual_snapshot(actual_ref, pre, artifacts)
    values: list[MetricInput] = []
    for metric in pre.metrics:
        identity = metric.mapping.identity
        matches = [i for i in actual.actuals if i.identity.metric_id == identity.metric_id]
        selected = matches[0] if matches else None
        conflict = (
            len(
                {
                    canonical(i.model_dump(mode="json", exclude={"observation_id", "known_at"}))
                    for i in matches
                }
            )
            > 1
        )
        consensus = metric.consensus
        actual_identity = None if selected is None else selected.identity
        if selected and selected.scheduled_at != pre.calendar.schedule.scheduled_at:
            actual_identity = selected.identity.model_copy(update={"release_id": "unknown"})
        values.append(
            MetricInput(
                identity=identity,
                actual_identity=actual_identity,
                actual=None if selected is None else selected.value,
                consensus=None
                if consensus is None or consensus.consensus is None
                else consensus.consensus.value,
                actual_observation_id=None if selected is None else selected.observation_id,
                consensus_observation_id=None
                if consensus is None
                else consensus.artifact_observation_id,
                source_conflict=conflict,
            )
        )
    return tuple(values)


def _load_facts(ref: EventReference, artifacts: ArtifactStore) -> ScenarioFacts:
    facts = read_model(ref, "facts", ScenarioFacts, artifacts)
    pre_ref = observation_ref(facts.pre_freeze_observation_id, "pre", artifacts)
    actual_ref = observation_ref(facts.actual_snapshot_observation_id, "actual", artifacts)
    pre = load_pre_event(pre_ref, artifacts)
    actual = load_actual_snapshot(actual_ref, pre, artifacts)
    if (
        facts.pre_freeze_sha256 != pre.sha256
        or facts.actual_snapshot_sha256 != actual.sha256
        or facts.policy_sha256 != digest(pre.policy.model_dump(mode="json"))
        or facts.comparison != compare_metrics(_inputs(pre_ref, actual_ref, artifacts))
        or not actual.archive_written_at
        <= facts.assessment_completed_at
        <= facts.archive_written_at
    ):
        raise failure("assessment_facts_not_reproduced")
    return facts


def assess_event(
    pre_ref: EventReference,
    actual_ref: EventReference,
    artifacts: ArtifactStore,
    features: FeatureStore,
    *,
    clock: Callable[[], datetime],
) -> EventReference:
    pre = load_pre_event(pre_ref, artifacts)
    actual = load_actual_snapshot(actual_ref, pre, artifacts)
    comparison = compare_metrics(_inputs(pre_ref, actual_ref, artifacts))
    completed = utc(clock())
    written = utc(clock())
    if not actual.archive_written_at <= completed <= written:
        raise failure("assessment_clock_before_inputs")
    facts = ScenarioFacts(
        pre_freeze_observation_id=pre_ref.artifact_observation_id,
        actual_snapshot_observation_id=actual_ref.artifact_observation_id,
        pre_freeze_sha256=pre.sha256,
        actual_snapshot_sha256=actual.sha256,
        policy_sha256=digest(pre.policy.model_dump(mode="json")),
        comparison=comparison,
        assessment_completed_at=completed,
        archive_written_at=written,
    )
    key = digest({"pre": pre.sha256, "actual": actual.sha256})
    facts_ref = register_fact(
        features,
        artifacts,
        archive_model(facts, "facts", artifacts, written),
        source_id="t403:facts:" + key,
        feature_type="event_scenario_facts",
        known_at=written,
    )
    saved = _load_facts(facts_ref, artifacts)
    if (
        saved.pre_freeze_observation_id != pre_ref.artifact_observation_id
        or saved.actual_snapshot_observation_id != actual_ref.artifact_observation_id
    ):
        raise failure("assessment_registered_for_other_inputs")
    return _receipt(saved, facts_ref, key, artifacts, features, clock)


def _receipt(
    saved: ScenarioFacts,
    facts_ref: EventReference,
    key: str,
    artifacts: ArtifactStore,
    features: FeatureStore,
    clock: Callable[[], datetime],
) -> EventReference:
    # 此时事实 Feature 已完成 COMMIT；此时钟观测事实已经耐久，不冒充精确的数据库提交时刻。
    persisted = utc(clock())
    if persisted < saved.archive_written_at:
        raise failure("bulletin_clock_before_durable_facts")
    result = ScenarioAssessment(
        pre_freeze_sha256=saved.pre_freeze_sha256,
        actual_snapshot_sha256=saved.actual_snapshot_sha256,
        policy_sha256=saved.policy_sha256,
        facts_observation_id=facts_ref.artifact_observation_id,
        comparison=saved.comparison,
        assessment_completed_at=saved.assessment_completed_at,
        archive_written_at=persisted,
        bulletin_persisted_at=persisted,
        latency_lower_seconds=None,
        latency_upper_seconds=None,
        within_five_minutes=None,
        publication_proof_id=None,
    )
    candidate = archive_model(result, "assessment", artifacts, persisted)
    ref = register_fact(
        features,
        artifacts,
        candidate,
        source_id="t403:assessment:" + key,
        feature_type="event_scenario_assessment",
        known_at=persisted,
    )
    loaded = load_assessment(ref, artifacts)
    if loaded.facts_observation_id != facts_ref.artifact_observation_id:
        raise failure("assessment_receipt_for_other_facts")
    return ref


def load_assessment(ref: EventReference, artifacts: ArtifactStore) -> ScenarioAssessment:
    try:
        result = read_model(ref, "assessment", ScenarioAssessment, artifacts)
        facts = _load_facts(
            observation_ref(result.facts_observation_id, "facts", artifacts), artifacts
        )
        if (
            result.comparison != facts.comparison
            or result.pre_freeze_sha256 != facts.pre_freeze_sha256
            or result.actual_snapshot_sha256 != facts.actual_snapshot_sha256
            or result.policy_sha256 != facts.policy_sha256
            or result.assessment_completed_at != facts.assessment_completed_at
            or result.bulletin_persisted_at != result.archive_written_at
            or result.bulletin_persisted_at < facts.archive_written_at
            or any(
                v is not None
                for v in (
                    result.latency_lower_seconds,
                    result.latency_upper_seconds,
                    result.within_five_minutes,
                    result.publication_proof_id,
                )
            )
        ):
            raise failure("assessment_not_reproduced")
        return result
    except (ValueError, TypeError):
        raise failure("assessment_original_invalid") from None
