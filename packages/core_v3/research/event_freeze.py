"""真实 PREPARE owner 冻结事件原件；恢复不会重新选择来源。"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import cast

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.events.storage import EventStore
from packages.core_v3.feature_store.consensus_models import canonical, utc
from packages.core_v3.feature_store.consensus_query import read_consensus_as_of
from packages.core_v3.feature_store.release_models import MetricMapping
from packages.core_v3.feature_store.release_query import actual_known_by, read_actual_as_of
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.event_scenario_models import (
    ActualSnapshot,
    FrozenMetric,
    PreEventFreeze,
    ScenarioPolicy,
)
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.event_actual_proof import load_actual_snapshot
from packages.core_v3.research.event_input_proof import (
    EventReference,
    archive_configuration,
    archive_model,
    configuration_ref,
    failure,
    load_pre_event,
    read_configuration,
    verify_pre,
)
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchState

__all__ = ["EventInputFreezer", "archive_configuration", "load_pre_event"]


def preparing(context: StageContext, executions: ExecutionStore, now: datetime) -> None:
    actual = executions.store.get_run(context.run.run_id)
    owner = executions.get_attempt(context.attempt_id)
    latest = executions.latest_attempt(context.run.run_id, ResearchStage.PREPARE)
    if (
        actual != context.run
        or actual is None
        or actual.stage is not ResearchStage.PREPARE
        or actual.state is not ResearchState.RUNNING
        or owner.status != "executing"
        or owner.run_id != actual.run_id
        or owner.stage is not actual.stage
        or latest is None
        or latest.attempt_id != owner.attempt_id
        or actual.as_of > now
    ):
        raise CoreError(
            ErrorCode.STAGE_TRANSITION_INVALID,
            "事件冻结需要真实已发生的 PREPARE owner。",
            reason="event_freeze_requires_real_prepare",
        )


class EventInputFreezer:
    def __init__(
        self,
        features: FeatureStore,
        artifacts: ArtifactStore,
        events: EventStore,
        executions: ExecutionStore,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if len({features.db_path, artifacts.db_path, events.db_path, executions.db_path}) != 1:
            raise failure("event_stores_must_share_database")
        self.features, self.artifacts, self.events, self.executions = (
            features,
            artifacts,
            events,
            executions,
        )
        self.clock = clock or (lambda: datetime.now(UTC))

    def freeze_pre_event(
        self,
        context: StageContext,
        *,
        event_id: str,
        policy_ref: EventReference,
        mapping_refs: tuple[EventReference, ...],
    ) -> EventReference:
        saved = context.run.checkpoint.get("event_pre_freeze")
        if saved is not None:
            ref = EventReference.model_validate_json(canonical(saved))
            pre = load_pre_event(ref, self.artifacts)
            if (
                pre.pre_run_id != context.run.run_id
                or pre.cutoff != context.run.as_of
                or pre.calendar.schedule.event_id != event_id
                or pre.policy_observation_id != policy_ref.artifact_observation_id
                or policy_ref
                != configuration_ref(pre.policy_observation_id, "policy", self.artifacts)
                or tuple(m.mapping_observation_id for m in pre.metrics)
                != tuple(r.artifact_observation_id for r in mapping_refs)
                or mapping_refs
                != tuple(
                    configuration_ref(m.mapping_observation_id, "mapping", self.artifacts)
                    for m in pre.metrics
                )
            ):
                raise failure("pre_restore_identity_mismatch")
            return ref
        now = utc(self.clock())
        preparing(context, self.executions, now)
        pre = self._collect(context, event_id, policy_ref, mapping_refs, now)
        return self._archive_pre(context, pre)

    def _archive_pre(self, context: StageContext, pre: PreEventFreeze) -> EventReference:
        verify_pre(pre, self.artifacts)
        now = utc(self.clock())
        scheduled = pre.calendar.schedule.scheduled_at
        if scheduled is None or not pre.cutoff <= now < scheduled:
            raise failure("pre_freeze_crossed_release_deadline")
        if any(actual_known_by(self.features, self.artifacts, m.mapping, now) for m in pre.metrics):
            raise failure("actual_already_known_before_freeze")
        preparing(context, self.executions, now)
        now = utc(self.clock())
        if not pre.cutoff <= now < scheduled:
            raise failure("pre_freeze_crossed_release_deadline")
        pre = PreEventFreeze.model_validate(
            {**pre.model_dump(mode="python"), "archive_written_at": now}
        )
        ref = archive_model(pre, "pre", self.artifacts, now)
        completed_at = utc(self.clock())
        if not pre.cutoff <= completed_at < scheduled:
            raise failure("pre_freeze_crossed_release_deadline")
        context.save_checkpoint(
            {
                **context.run.checkpoint,
                "event_pre_freeze": cast(dict[str, JsonValue], ref.model_dump(mode="json")),
            }
        )
        return ref

    def _collect(
        self,
        context: StageContext,
        event_id: str,
        policy_ref: EventReference,
        mapping_refs: tuple[EventReference, ...],
        now: datetime,
    ) -> PreEventFreeze:
        cutoff = context.run.as_of
        calendar = self.events.read_as_of(event_id, cutoff)
        if (
            calendar is None
            or calendar.schedule.status != "scheduled"
            or calendar.schedule.scheduled_at is None
            or now >= calendar.schedule.scheduled_at
        ):
            raise failure("event_not_before_scheduled_release")
        fetches = [
            f
            for f in self.events.fetches(calendar.fetch.source.source_id)
            if f.received_at < cutoff
        ]
        if not fetches or not fetches[-1].complete:
            raise failure("calendar_latest_fetch_failed")
        policy = read_configuration(policy_ref, ScenarioPolicy, self.artifacts, cutoff)
        metrics: list[FrozenMetric] = []
        for ref in mapping_refs:
            metric = self._metric(ref, cutoff, now)
            if (
                metric.mapping.identity.release_id != event_id
                or metric.mapping.identity.family != calendar.schedule.binding.family
                or metric.mapping.identity.metric_id not in calendar.schedule.binding.metric_ids
            ):
                raise failure("mapping_release_identity_mismatch")
            metrics.append(metric)
        return PreEventFreeze(
            pre_run_id=context.run.run_id,
            cutoff=cutoff,
            archive_written_at=now,
            calendar=calendar,
            policy=policy,
            policy_observation_id=policy_ref.artifact_observation_id,
            metrics=tuple(metrics),
        )

    def _metric(self, ref: EventReference, cutoff: datetime, now: datetime) -> FrozenMetric:
        mapping = read_configuration(ref, MetricMapping, self.artifacts, cutoff)
        if actual_known_by(self.features, self.artifacts, mapping, now):
            raise failure("actual_already_known_before_freeze")
        try:
            item = read_consensus_as_of(
                self.features,
                self.artifacts,
                event_id=mapping.provider_event_id,
                metric_id=mapping.metric.metric_id,
                as_of=cutoff,
            )
        except CoreError as error:
            if (
                error.code is not ErrorCode.FEATURE_NOT_FOUND
                or error.context.get("reason") != "consensus_missing"
            ):
                raise
            item = None
        return FrozenMetric(
            mapping=mapping,
            mapping_observation_id=ref.artifact_observation_id,
            consensus=item,
            reason="missing_consensus" if item is None else None,
        )

    def freeze_actual(
        self,
        context: StageContext,
        pre_ref: EventReference,
        *,
        previous_snapshot: EventReference | None = None,
    ) -> EventReference:
        pre = load_pre_event(pre_ref, self.artifacts)
        saved = context.run.checkpoint.get("event_actual_snapshot")
        if saved is not None:
            ref = EventReference.model_validate_json(canonical(saved))
            snapshot = load_actual_snapshot(ref, pre, self.artifacts)
            if previous_snapshot is not None:
                load_actual_snapshot(previous_snapshot, pre, self.artifacts)
                if snapshot.previous_snapshot_id != previous_snapshot.artifact_observation_id:
                    raise failure("actual_restore_parent_changed")
            if (
                snapshot.post_run_id != context.run.run_id
                or snapshot.post_as_of != context.run.as_of
            ):
                raise failure("actual_restore_wrong_run")
            return ref
        preparing(context, self.executions, utc(self.clock()))
        if context.run.run_id == pre.pre_run_id or context.run.as_of <= pre.archive_written_at:
            raise failure("actual_requires_new_post_run")
        prior_id = None
        if previous_snapshot is not None:
            prior = load_actual_snapshot(previous_snapshot, pre, self.artifacts)
            if prior.post_as_of >= context.run.as_of:
                raise failure("actual_revision_clock_invalid")
            prior_id = previous_snapshot.artifact_observation_id
        actuals = tuple(
            value
            for metric in pre.metrics
            for value in read_actual_as_of(
                self.features, self.artifacts, mapping=metric.mapping, as_of=context.run.as_of
            )
        )
        now = utc(self.clock())
        preparing(context, self.executions, now)
        snapshot = ActualSnapshot(
            post_run_id=context.run.run_id,
            post_as_of=context.run.as_of,
            pre_freeze_sha256=pre.sha256,
            archive_written_at=now,
            actuals=actuals,
            previous_snapshot_id=prior_id,
        )
        ref = archive_model(snapshot, "actual", self.artifacts, now)
        context.save_checkpoint(
            {
                **context.run.checkpoint,
                "event_actual_snapshot": cast(dict[str, JsonValue], ref.model_dump(mode="json")),
                "event_parent_pre_freeze": cast(
                    dict[str, JsonValue], pre_ref.model_dump(mode="json")
                ),
            }
        )
        return ref
