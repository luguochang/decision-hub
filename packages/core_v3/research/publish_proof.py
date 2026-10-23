"""发布只读反查审核原生证明，跨阶段读取不构造伪上下文。"""

from dataclasses import replace

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.dsh_events import DshTurnResult, integer
from packages.core_v3.research.dsh_outcomes import ReplayDshSession
from packages.core_v3.research.execution_store import ExecutionStore, StageAttempt
from packages.core_v3.research.model_turn_models import ModelTurnExecution, canonical
from packages.core_v3.research.model_turn_store import TurnStore, mapping, parse
from packages.core_v3.research.review_bindings import (
    REVIEW_SLOT,
    make_review_binding,
    review_materials,
    review_prompt,
)
from packages.core_v3.research.review_inputs import VerifiedReviewInputs
from packages.core_v3.research.review_models import ReviewDecision, ReviewResponse
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import ResearchRun, ResearchStage


def invalid(reason: str) -> CoreError:
    return CoreError(
        ErrorCode.STAGE_TRANSITION_INVALID, "发布审核原件与当前研究不一致。", reason=reason
    )


def review_owner(run: ResearchRun, executions: ExecutionStore) -> StageAttempt:
    owner = executions.latest_attempt(run.run_id, ResearchStage.REVIEW)
    if owner is None or (
        owner.run_id != run.run_id
        or owner.stage is not ResearchStage.REVIEW
        or owner.status != "completed"
        or owner.finished_at is None
    ):
        raise invalid("publish_review_not_completed")
    return owner


def _ancestors(run: ResearchRun, executions: ExecutionStore, attempt_id: str) -> set[str]:
    seen: set[str] = set()
    while attempt_id not in seen:
        seen.add(attempt_id)
        owner = executions.get_attempt(attempt_id)
        if owner.run_id != run.run_id or owner.stage is not ResearchStage.REVIEW:
            raise invalid("publish_review_owner_mismatch")
        if owner.previous_attempt_id is None:
            return seen
        attempt_id = owner.previous_attempt_id
    raise invalid("publish_review_attempt_cycle")


def _parent(store: TurnStore, previous: ModelTurnExecution, current: ModelTurnExecution) -> None:
    fields = (
        "run_id",
        "symbol",
        "horizon",
        "slot",
        "input_manifest",
        "input_sha256",
        "workspace_path",
        "preset",
        "requested_session_id",
    )
    if (
        current.parent_cassette_id != previous.cassette_id
        or current.as_of != previous.as_of
        or current.stage is not previous.stage
        or any(
            canonical(getattr(current, key)) != canonical(getattr(previous, key)) for key in fields
        )
    ):
        raise invalid("publish_review_segment_parent_mismatch")
    intent = (
        previous.intent
        if current.mode == "replay"
        else replace(previous.intent, baseline=store.baseline(previous))
    )
    if (
        current.mode == "send"
        or current.intent != intent
        or current.send != (previous.send if current.mode == "replay" else False)
    ):
        raise invalid("publish_review_segment_intent_mismatch")


def _segment(
    run: ResearchRun,
    inputs: VerifiedReviewInputs,
    executions: ExecutionStore,
    store: TurnStore,
    owner: StageAttempt,
) -> ModelTurnExecution:
    ancestors = _ancestors(run, executions, owner.attempt_id)
    turns = mapping(run.checkpoint.get("model_turns"))
    values = mapping(run.checkpoint.get("model_turn_segments")).get(REVIEW_SLOT)
    if not isinstance(values, list) or not values:
        raise invalid("publish_review_segments_missing")
    binding, prompt = make_review_binding(inputs), review_prompt(review_materials(inputs))
    previous: ModelTurnExecution | None = None
    seen: set[str] = set()
    for value in values:
        item = parse(value)
        store.verify_recorded(item)
        if (
            (item.run_id, item.symbol, item.horizon, item.as_of, item.stage, item.slot)
            != (run.run_id, run.symbol, run.horizon, run.as_of, ResearchStage.REVIEW, REVIEW_SLOT)
            or item.attempt_id not in ancestors
            or item.cassette_id in seen
            or canonical(item.input_manifest) != canonical(binding)
            or item.intent.text != prompt
            or item.requested_session_id is not None
        ):
            raise invalid("publish_review_segment_binding_mismatch")
        seen.add(item.cassette_id)
        if previous is None:
            if item.mode != "send" or not item.send or item.parent_cassette_id is not None:
                raise invalid("publish_review_initial_segment_invalid")
        else:
            _parent(store, previous, item)
            if previous.attempt_id not in _ancestors(run, executions, item.attempt_id):
                raise invalid("publish_review_segment_lineage_mismatch")
        previous = item
    if previous is None or canonical(turns.get(REVIEW_SLOT)) != canonical(values[-1]):
        raise invalid("publish_review_current_segment_mismatch")
    if (
        previous.attempt_id != owner.attempt_id
        or not previous.turn_recorded
        or not store.is_armed(previous)
    ):
        raise invalid("publish_review_current_owner_or_outcome_mismatch")
    return previous


def _logs(result: DshTurnResult, logs: SessionLogStore | None) -> None:
    if logs is None:
        return
    actual = {entry.event_seq: entry.event for entry in logs.read(result.session_id)}
    if any(
        canonical(actual.get(integer(event.get("seq")))) != canonical(event)
        for event in result.events
    ):
        raise invalid("publish_review_log_proof_mismatch")


async def verify_review_proof(
    run: ResearchRun,
    inputs: VerifiedReviewInputs,
    cassettes: CassetteStore,
    executions: ExecutionStore,
    store: TurnStore,
    logs: SessionLogStore | None,
    owner: StageAttempt,
) -> ReviewDecision:
    execution = _segment(run, inputs, executions, store, owner)
    result = await ReplayDshSession(cassettes, execution.cassette_id).complete(
        execution.intent, send=execution.send
    )
    _logs(result, logs)
    response = ReviewResponse.model_validate_json(canonical(result.output))
    plan = inputs.plan
    decision = ReviewDecision(
        **response.model_dump(),
        run_id=run.run_id,
        symbol=plan.symbol,
        horizon=plan.horizon,
        as_of=run.as_of,
        target_end=plan.target_end,
        attempt_id=owner.attempt_id,
        plan_sha256=digest(plan.model_dump(mode="json")),
        forecast_sha256=plan.forecast_sha256,
        cost_manifest_sha256=plan.cost_inputs_sha256,
        evidence_sha256=digest(inputs.parents.inputs.evidence.model_dump(mode="json")),
        input_manifest=make_review_binding(inputs),
        input_sha256=execution.input_sha256,
        session_id=result.session_id,
        request_id=result.request_id,
        cassette_id=execution.cassette_id,
        turn=result.turn,
        end_seq=result.end_seq,
        original_response=result.output,
    )
    if canonical(run.checkpoint.get("review")) != canonical(decision.model_dump(mode="json")):
        raise invalid("publish_review_business_original_mismatch")
    if decision.verdict != "approve":
        raise CoreError(
            ErrorCode.REVIEW_REJECTED,
            "审核尚未批准，不能发布。",
            reason="publish_review_not_approved",
        )
    return decision
