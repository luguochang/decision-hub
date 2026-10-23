"""PLAN 只消费当前已完成预测的不可变原件，不把业务检查点当作证明。"""

from dataclasses import dataclass, replace
from pathlib import Path

from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.aggregation_models import ForecastAggregate
from packages.core_v3.forecast.aggregator import aggregate_views
from packages.core_v3.forecast.bindings import (
    FORECAST_ROLES,
    forecast_materials,
    forecast_prompt,
    make_view_binding,
)
from packages.core_v3.forecast.input_models import ForecastInputs, digest
from packages.core_v3.forecast.inputs import load_forecast_inputs
from packages.core_v3.forecast.llm_models import ForecastResponse, ForecastView
from packages.core_v3.forecast.plan_cost_inputs import load_plan_cost_inputs
from packages.core_v3.forecast.plan_cost_models import PlanCostInputs
from packages.core_v3.forecast.probabilities import round_probabilities
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.dsh_events import DshTurnResult, integer
from packages.core_v3.research.dsh_outcomes import ReplayDshSession
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.forecast_rounds import ForecastRound
from packages.core_v3.research.model_turn_models import ModelTurnExecution, canonical
from packages.core_v3.research.model_turn_store import TurnStore, mapping, parse
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import (
    ResearchRun,
    ResearchStage,
    ResearchState,
)

_KEYS = (
    "prepared",
    "evidence",
    "evidence_execution",
    "evidence_turn",
    "evidence_session",
    "base_rate_inputs",
    "forecast",
    "forecast_views",
    "forecast_round",
    "model_turns",
    "model_turn_segments",
    "plan_cost_inputs",
)


@dataclass(frozen=True)
class VerifiedPlanInputs:
    inputs: ForecastInputs
    forecast: ForecastAggregate
    costs: PlanCostInputs


def invalid(reason: str) -> CoreError:
    return CoreError(
        ErrorCode.STAGE_TRANSITION_INVALID, "方案输入与当前研究原件不一致。", reason=reason
    )


def _authority(run: ResearchRun, executions: ExecutionStore, expected_stage: ResearchStage) -> None:
    if expected_stage not in (ResearchStage.PLAN, ResearchStage.REVIEW, ResearchStage.PUBLISH):
        raise invalid("plan_expected_stage_invalid")
    actual = executions.store.get_run(run.run_id)
    if (
        actual is None
        or (actual.run_id, actual.symbol, actual.horizon, actual.as_of)
        != (run.run_id, run.symbol, run.horizon, run.as_of)
        or actual.state is not ResearchState.RUNNING
        or actual.stage is not expected_stage
        or run.state is not ResearchState.RUNNING
        or run.stage is not expected_stage
    ):
        raise invalid("plan_run_identity_or_stage_mismatch")
    if any(
        canonical(actual.checkpoint.get(key)) != canonical(run.checkpoint.get(key)) for key in _KEYS
    ):
        raise invalid("plan_upstream_checkpoint_changed")


def _ancestors(run: ResearchRun, executions: ExecutionStore, attempt_id: str) -> set[str]:
    seen: set[str] = set()
    while attempt_id not in seen:
        seen.add(attempt_id)
        owner = executions.get_attempt(attempt_id)
        if owner.run_id != run.run_id or owner.stage is not ResearchStage.FORECAST:
            raise invalid("plan_forecast_owner_mismatch")
        if owner.previous_attempt_id is None:
            return seen
        attempt_id = owner.previous_attempt_id
    raise invalid("plan_forecast_attempt_cycle")


def _round(
    run: ResearchRun, inputs: ForecastInputs, executions: ExecutionStore
) -> tuple[str, set[str]]:
    owner = executions.latest_attempt(run.run_id, ResearchStage.FORECAST)
    if owner is None or owner.status != "completed" or owner.finished_at is None:
        raise invalid("plan_forecast_not_completed")
    ancestors = _ancestors(run, executions, owner.attempt_id)
    marker = ForecastRound.model_validate_json(canonical(run.checkpoint.get("forecast_round")))
    expected = run.run_id, run.symbol, run.horizon, run.as_of
    upstream = {
        key: digest(run.checkpoint.get(key)) for key in ("prepared", "evidence", "base_rate_inputs")
    }
    if (
        (marker.run_id, marker.symbol, marker.horizon, marker.as_of) != expected
        or marker.attempt_id not in ancestors
        or marker.upstream_sha256 != upstream
        or marker.input_sha256 != digest(inputs.input_manifest)
    ):
        raise invalid("plan_forecast_round_mismatch")
    return owner.attempt_id, ancestors


def _parent(store: TurnStore, previous: ModelTurnExecution, current: ModelTurnExecution) -> None:
    fixed = (
        "run_id",
        "symbol",
        "horizon",
        "as_of",
        "stage",
        "slot",
        "input_manifest",
        "input_sha256",
        "workspace_path",
        "preset",
        "requested_session_id",
    )
    if (
        current.parent_cassette_id != previous.cassette_id
        or any(
            canonical(getattr(current, key)) != canonical(getattr(previous, key))
            for key in fixed
            if key not in ("as_of", "stage")
        )
        or current.as_of != previous.as_of
        or current.stage is not previous.stage
    ):
        raise invalid("plan_forecast_segment_parent_mismatch")
    expected = (
        previous.intent
        if current.mode == "replay"
        else replace(previous.intent, baseline=store.baseline(previous))
    )
    if (
        current.mode == "send"
        or current.intent != expected
        or current.send != (previous.send if current.mode == "replay" else False)
    ):
        raise invalid("plan_forecast_segment_intent_mismatch")


def _segment(
    run: ResearchRun,
    inputs: ForecastInputs,
    store: TurnStore,
    executions: ExecutionStore,
    key: str,
    role: str,
    owner: str,
    ancestors: set[str],
) -> ModelTurnExecution:
    slot = "forecast:" + key
    turns = mapping(run.checkpoint.get("model_turns"))
    groups = mapping(run.checkpoint.get("model_turn_segments"))
    values = groups.get(slot)
    if not isinstance(values, list) or not values:
        raise invalid("plan_forecast_segments_missing")
    previous: ModelTurnExecution | None = None
    seen: set[str] = set()
    binding = make_view_binding(inputs, key, role)
    for value in values:
        item = parse(value)
        store.verify_recorded(item)
        if (
            (item.run_id, item.symbol, item.horizon, item.as_of, item.stage, item.slot)
            != (run.run_id, run.symbol, run.horizon, run.as_of, ResearchStage.FORECAST, slot)
            or item.attempt_id not in ancestors
            or item.cassette_id in seen
            or canonical(item.input_manifest) != canonical(binding)
            or item.intent.text != forecast_prompt(forecast_materials(inputs), role)
            or item.requested_session_id is not None
        ):
            raise invalid("plan_forecast_segment_binding_mismatch")
        seen.add(item.cassette_id)
        if previous is None:
            if item.mode != "send" or not item.send or item.parent_cassette_id is not None:
                raise invalid("plan_forecast_initial_segment_invalid")
        else:
            _parent(store, previous, item)
            if previous.attempt_id not in _ancestors(run, executions, item.attempt_id):
                raise invalid("plan_forecast_segment_lineage_mismatch")
        previous = item
    if previous is None or canonical(turns.get(slot)) != canonical(values[-1]):
        raise invalid("plan_forecast_current_segment_mismatch")
    if previous.attempt_id != owner or not previous.turn_recorded or not store.is_armed(previous):
        raise invalid("plan_forecast_current_owner_or_outcome_mismatch")
    return previous


def _output(view: ForecastView, execution: ModelTurnExecution, result: DshTurnResult) -> None:
    response = ForecastResponse.model_validate_json(canonical(result.output))
    if (
        round_probabilities(response.probabilities) != view.probabilities
        or response.adjustment_reason != view.adjustment_reason
        or response.evidence_source_ids != view.evidence_source_ids
        or (result.session_id, result.request_id, result.turn, result.end_seq)
        != (view.session_id, view.request_id, view.turn, view.end_seq)
        or execution.cassette_id != view.cassette_id
        or execution.input_sha256 != view.input_sha256
    ):
        raise invalid("plan_forecast_business_original_mismatch")


def _logs(result: DshTurnResult, logs: SessionLogStore | None) -> None:
    if logs is None:
        return
    entries = {entry.event_seq: entry.event for entry in logs.read(result.session_id)}
    if any(
        canonical(entries.get(integer(event.get("seq")))) != canonical(event)
        for event in result.events
    ):
        raise invalid("plan_forecast_log_proof_mismatch")


async def _forecast(
    run: ResearchRun,
    inputs: ForecastInputs,
    cassettes: CassetteStore,
    executions: ExecutionStore,
    store: TurnStore,
    logs: SessionLogStore | None,
) -> ForecastAggregate:
    owner, ancestors = _round(run, inputs, executions)
    saved = ForecastAggregate.model_validate_json(canonical(run.checkpoint.get("forecast")))
    indexed = mapping(run.checkpoint.get("forecast_views"))
    if set(indexed) != {key for key, _ in FORECAST_ROLES}:
        raise invalid("plan_forecast_views_index_invalid")
    for view, (key, role) in zip(saved.views, FORECAST_ROLES, strict=True):
        if canonical(indexed[key]) != canonical(view.model_dump(mode="json")):
            raise invalid("plan_forecast_view_index_mismatch")
        execution = _segment(run, inputs, store, executions, key, role, owner, ancestors)
        result = await ReplayDshSession(cassettes, execution.cassette_id).complete(
            execution.intent, send=execution.send
        )
        _output(view, execution, result)
        _logs(result, logs)
    derived = aggregate_views(inputs, saved.views)
    if canonical(derived.model_dump(mode="json")) != canonical(saved.model_dump(mode="json")):
        raise invalid("plan_forecast_aggregate_original_mismatch")
    return derived


async def load_plan_inputs(
    run: ResearchRun,
    features: FeatureStore,
    artifacts: ArtifactStore,
    cassettes: CassetteStore,
    executions: ExecutionStore,
    *,
    workspace_path: Path,
    preset: str = "decision-hub-v3",
    session_logs: SessionLogStore | None = None,
    expected_stage: ResearchStage = ResearchStage.PLAN,
) -> VerifiedPlanInputs:
    _authority(run, executions, expected_stage)
    try:
        inputs = await load_forecast_inputs(
            run,
            features,
            artifacts,
            cassettes,
            executions,
            expected_stage=expected_stage,
            session_logs=session_logs,
        )
        forecast = await _forecast(
            run,
            inputs,
            cassettes,
            executions,
            TurnStore(cassettes, str(workspace_path.resolve()), preset),
            session_logs,
        )
        costs = load_plan_cost_inputs(run, artifacts)
        _authority(run, executions, expected_stage)
        _round(run, inputs, executions)
        return VerifiedPlanInputs(inputs, forecast, costs)
    except (ValidationError, ValueError, TypeError, OverflowError) as error:
        raise invalid("plan_input_original_invalid") from error
