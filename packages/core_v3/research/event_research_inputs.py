"""当前真实PREPARE首次冻结；后续输入恢复仅读取exact原件。"""

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from packages.core_v3.feature_store.consensus_models import canonical, digest, utc
from packages.core_v3.feature_store.release_models import MetricMapping
from packages.core_v3.forecast.event_family import EventDirectionTarget, build_event_target
from packages.core_v3.forecast.event_scenario_models import PreEventFreeze
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.dsh_wire import json_object
from packages.core_v3.research.event_freeze import EventInputFreezer
from packages.core_v3.research.event_input_proof import (
    EventReference,
    load_pre_event,
    read_configuration,
)
from packages.core_v3.research.event_research_models import (
    EventResearchConfiguration,
    EventResearchManifest,
    EventResearchRef,
    VerifiedEventResearchInputs,
)
from packages.core_v3.research.event_turn_segments import ancestors, authority
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.model_turn_models import invalid
from packages.core_v3.research.runner_types import StageContext, StageResult
from packages.core_v3.research.state_machine import ResearchRun, ResearchStage, ResearchState


def _archive(
    value: BaseModel, kind: str, artifacts: ArtifactStore, now: datetime
) -> EventResearchRef:
    body = value.model_dump(mode="json", warnings="error")
    sha = digest(body)
    original = artifacts.put(
        canonical(body),
        source_id=f"t404:{kind}:{sha}",
        source_uri=f"event-research://{kind}/{sha}",
        known_at=now,
        media_type="application/json",
    )
    return EventResearchRef.model_validate(
        {
            "kind": kind,
            "artifact_observation_id": original.observation_id,
            "sha256": sha,
        }
    )


def _read[T: BaseModel](
    ref: EventResearchRef,
    kind: str,
    model: type[T],
    artifacts: ArtifactStore,
) -> tuple[T, datetime]:
    checked = EventResearchRef.model_validate(ref.model_dump(mode="python", warnings="error"))
    raw = artifacts.get_observation(checked.artifact_observation_id)
    if raw is None or (
        checked.kind != kind
        or raw.content_sha256 != checked.sha256
        or raw.source_id != f"t404:{kind}:{checked.sha256}"
        or raw.source_uri != f"event-research://{kind}/{checked.sha256}"
        or raw.media_type != "application/json"
    ):
        raise invalid("event_research_reference_invalid")
    body = artifacts.read(raw.content_sha256)
    value = model.model_validate_json(body)
    if canonical(value.model_dump(mode="json", warnings="error")) != body:
        raise invalid("event_research_original_not_canonical")
    return value, raw.known_at


def _sources(
    config: EventResearchConfiguration,
    artifacts: ArtifactStore,
    cutoff: datetime,
    *,
    allow_equal: bool = False,
) -> dict[str, str]:
    result: dict[str, str] = {}
    for ref in config.sources:
        original = artifacts.get_observation(ref.observation_id)
        if original is None or (
            (original.content_sha256, original.source_id, original.known_at)
            != (ref.content_sha256, ref.source_id, ref.known_at)
            or (ref.known_at > cutoff if allow_equal else ref.known_at >= cutoff)
        ):
            raise invalid("event_research_source_original_invalid")
        result[ref.source_id] = artifacts.read(original.content_sha256).decode("utf-8")
    return result


def archive_event_configuration(
    config: EventResearchConfiguration,
    artifacts: ArtifactStore,
    *,
    clock: Callable[[], datetime],
) -> EventResearchRef:
    checked = EventResearchConfiguration.model_validate(
        config.model_dump(mode="python", warnings="error")
    )
    now = utc(clock())
    if checked.configured_at > now or any(ref.known_at > now for ref in checked.sources):
        raise invalid("event_configuration_from_future")
    _sources(checked, artifacts, now, allow_equal=True)
    return _archive(checked, "configuration", artifacts, now)


def _configuration(
    ref: EventResearchRef, artifacts: ArtifactStore, cutoff: datetime
) -> EventResearchConfiguration:
    config, known = _read(ref, "configuration", EventResearchConfiguration, artifacts)
    if not config.configured_at <= known < cutoff:
        raise invalid("event_configuration_not_known_before_cutoff")
    _sources(config, artifacts, cutoff)
    return config


def _identities(config: EventResearchConfiguration, mappings: tuple[MetricMapping, ...]) -> None:
    by_id = {mapping.identity.metric_id: mapping for mapping in mappings}
    if set(by_id) != set(config.axis_bindings.values()) or len(mappings) != 2:
        raise invalid("event_axes_mapping_mismatch")
    periods: set[str] = set()
    for axis, basis in zip(config.pack.metric_ids, config.pack.statistical_bases, strict=True):
        identity = by_id[config.axis_bindings[axis]].identity
        if not identity.proven or (
            identity.family,
            identity.statistical_basis,
            identity.seasonal_adjustment,
            identity.phase,
            identity.unit,
            identity.rate_basis,
        ) != ("CPI", basis, "SA", "initial", "%", "not_applicable"):
            raise invalid("event_axis_full_identity_invalid")
        periods.add(identity.reference_period)
    if len(periods) != 1:
        raise invalid("event_axis_reference_period_mismatch")


def _target(run: ResearchRun, pre: PreEventFreeze) -> EventDirectionTarget:
    symbol = run.symbol
    scheduled = pre.calendar.schedule.scheduled_at
    if symbol not in ("BTC-USDT-PERP", "ETH-USDT-PERP") or scheduled is None:
        raise invalid("event_target_identity_invalid")
    if symbol == "BTC-USDT-PERP":
        return build_event_target(
            symbol="BTC-USDT-PERP",
            horizon=run.horizon,
            scheduled_at=scheduled,
            pre_cutoff=run.as_of,
        )
    return build_event_target(
        symbol="ETH-USDT-PERP", horizon=run.horizon, scheduled_at=scheduled, pre_cutoff=run.as_of
    )


def load_event_research_inputs(
    run: ResearchRun,
    artifacts: ArtifactStore,
    executions: ExecutionStore,
    *,
    expected_stage: ResearchStage,
    workspace_path: Path,
    preset: str = "decision-hub-v3",
) -> VerifiedEventResearchInputs:
    authority(run, executions)
    if run.stage is not expected_stage or run.state is not ResearchState.RUNNING:
        raise invalid("event_research_stage_invalid")
    ref = EventResearchRef.model_validate_json(
        canonical(run.checkpoint.get("event_research_inputs"))
    )
    manifest, known = _read(ref, "inputs", EventResearchManifest, artifacts)
    config = _configuration(manifest.configuration_ref, artifacts, run.as_of)
    pre = load_pre_event(manifest.pre_ref, artifacts)
    _identities(config, tuple(metric.mapping for metric in pre.metrics))
    owner = executions.latest_attempt(run.run_id, ResearchStage.PREPARE)
    if owner is None or owner.status != (
        "executing" if expected_stage is ResearchStage.PREPARE else "completed"
    ):
        raise invalid("event_prepare_latest_owner_invalid")
    expected = _target(run, pre)
    if (
        artifacts.db_path != executions.db_path
        or manifest.run_id != run.run_id
        or manifest.archive_written_at != known
        or manifest.target != expected
        or manifest.target.symbol != run.symbol
        or pre.pre_run_id != run.run_id
        or pre.cutoff != run.as_of
        or pre.archive_written_at > known
        or pre.calendar.schedule.binding.family != "CPI"
        or manifest.workspace_path != str(workspace_path.resolve())
        or manifest.preset != preset
        or manifest.pack_sha256 != digest(config.pack.model_dump(mode="json"))
        or manifest.source_ids != tuple(source.source_id for source in config.sources)
        or manifest.prepare_attempt_id
        not in ancestors(run, ResearchStage.PREPARE, owner.attempt_id, executions)
    ):
        raise invalid("event_research_frozen_identity_mismatch")
    result = VerifiedEventResearchInputs(
        manifest, pre, config, _sources(config, artifacts, run.as_of)
    )
    authority(run, executions)
    if executions.latest_attempt(run.run_id, ResearchStage.PREPARE) != owner:
        raise invalid("event_prepare_owner_changed")
    return result


class EventPrepareStage:
    def __init__(
        self,
        freezer: EventInputFreezer,
        artifacts: ArtifactStore,
        executions: ExecutionStore,
        *,
        event_id: str,
        policy_ref: EventReference,
        mapping_refs: tuple[EventReference, ...],
        configuration_ref: EventResearchRef,
        workspace_path: Path,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        preset: str = "decision-hub-v3",
    ) -> None:
        self.freezer, self.artifacts, self.executions = freezer, artifacts, executions
        self.event_id, self.policy, self.mappings = event_id, policy_ref, mapping_refs
        self.configuration, self.workspace, self.clock, self.preset = (
            configuration_ref,
            workspace_path,
            clock,
            preset,
        )

    async def resume(self, context: StageContext) -> StageResult:
        return await self.execute(context)

    async def execute(self, context: StageContext) -> StageResult:
        if "event_research_inputs" in context.run.checkpoint:
            saved = load_event_research_inputs(
                context.run,
                self.artifacts,
                self.executions,
                expected_stage=ResearchStage.PREPARE,
                workspace_path=self.workspace,
                preset=self.preset,
            )
            if (
                saved.manifest.configuration_ref != self.configuration
                or saved.pre.calendar.schedule.event_id != self.event_id
            ):
                raise invalid("event_prepare_restore_configuration_mismatch")
            return StageResult(context.run.checkpoint)
        config = _configuration(self.configuration, self.artifacts, context.run.as_of)
        _identities(
            config,
            tuple(
                read_configuration(ref, MetricMapping, self.artifacts, context.run.as_of)
                for ref in self.mappings
            ),
        )
        pre_ref = self.freezer.freeze_pre_event(
            context,
            event_id=self.event_id,
            policy_ref=self.policy,
            mapping_refs=self.mappings,
        )
        pre = load_pre_event(pre_ref, self.artifacts)
        if pre.calendar.schedule.scheduled_at is None:
            raise invalid("event_scheduled_clock_unknown")
        now = utc(self.clock())
        value = EventResearchManifest(
            run_id=context.run.run_id,
            pre_ref=pre_ref,
            configuration_ref=self.configuration,
            prepare_attempt_id=context.attempt_id,
            archive_written_at=now,
            target=_target(context.run, pre),
            workspace_path=str(self.workspace.resolve()),
            preset=self.preset,
            pack_sha256=digest(config.pack.model_dump(mode="json")),
            source_ids=tuple(ref.source_id for ref in config.sources),
        )
        ref = _archive(value, "inputs", self.artifacts, now)
        if not context.run.as_of <= utc(self.clock()) < value.target.scheduled_at:
            raise invalid("event_inputs_crossed_release_deadline")
        context.save_checkpoint(
            {
                **context.run.checkpoint,
                "event_research_inputs": json_object(ref.model_dump(mode="json")),
            }
        )
        return StageResult(context.run.checkpoint)
