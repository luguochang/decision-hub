"""事件证据/三视角/候选stage；每份业务原答先由共用壳耐久记录。"""

from dataclasses import dataclass

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.consensus_models import utc
from packages.core_v3.research.dsh_wire import json_object
from packages.core_v3.research.event_research_bindings import (
    EVIDENCE_SLOT,
    event_prompt,
    evidence_materials,
    make_event_binding,
)
from packages.core_v3.research.event_research_inputs import load_event_research_inputs
from packages.core_v3.research.event_research_models import (
    EventEvidenceRecord,
    EventResearchServices,
    EventTurnData,
    VerifiedEventResearchInputs,
)
from packages.core_v3.research.event_turn_proof import RecordedEventTurnProof, verify_event_turn
from packages.core_v3.research.event_turn_segments import authority
from packages.core_v3.research.evidence_models import EvidenceResponse
from packages.core_v3.research.model_turn_models import RecordedModelTurn, canonical, invalid
from packages.core_v3.research.model_turn_store import mapping, parse
from packages.core_v3.research.runner_types import StageContext, StageResult
from packages.core_v3.research.state_machine import JsonValue, ResearchRun, ResearchStage


def inputs_for(run: ResearchRun, services: EventResearchServices) -> VerifiedEventResearchInputs:
    if run.stage is None:
        raise invalid("event_stage_missing")
    return load_event_research_inputs(
        run,
        services.artifacts,
        services.executions,
        expected_stage=run.stage,
        workspace_path=services.workspace_path,
        preset=services.preset,
    )


async def complete_turn(
    context: StageContext,
    services: EventResearchServices,
    inputs: VerifiedEventResearchInputs,
    slot: str,
    materials: dict[str, JsonValue],
) -> RecordedModelTurn:
    authority(context.run, services.executions)
    stage = context.run.stage
    if stage is None:
        raise invalid("event_stage_missing")
    owner = services.executions.latest_attempt(context.run.run_id, stage)
    if owner is None or owner.attempt_id != context.attempt_id or owner.status != "executing":
        raise invalid("event_stage_not_current_owner")
    now = utc(services.clock())
    if not context.run.as_of <= now < inputs.manifest.target.scheduled_at:
        raise invalid("event_model_turn_outside_pre_window")
    executor = services.executor
    if executor is None or (
        executor.cassettes.db_path != services.cassettes.db_path
        or executor.logs.db_path != services.session_logs.db_path
        or executor.workspace_path != services.workspace_path.resolve()
        or executor.preset != services.preset
    ):
        raise invalid("event_model_executor_unavailable_or_mismatch")
    return await executor.complete(
        context,
        slot=slot,
        input_manifest=make_event_binding(inputs, slot, materials),
        prompt=event_prompt(slot, materials),
    )


def turn_data(execution_value: JsonValue, recorded: RecordedModelTurn) -> EventTurnData:
    execution = parse(execution_value)
    result = recorded.result
    return EventTurnData(
        run_id=execution.run_id,
        stage=execution.stage,
        slot=execution.slot,
        attempt_id=execution.attempt_id,
        input_sha256=recorded.input_sha256,
        cassette_id=recorded.cassette_id,
        session_id=result.session_id,
        request_id=result.request_id,
        turn=result.turn,
        end_seq=result.end_seq,
        original_response=result.output,
    )


def evidence_record(
    data: EventTurnData,
    inputs: VerifiedEventResearchInputs,
) -> EventEvidenceRecord:
    response = EvidenceResponse.model_validate_json(canonical(data.original_response))
    for item in response.items:
        source = inputs.source_texts.get(item.source_id)
        if source is None or item.quote not in source:
            raise CoreError(
                ErrorCode.EVIDENCE_INSUFFICIENT,
                "事件证据未对应冻结原文。",
                reason="event_quote_not_in_original",
            )
    return EventEvidenceRecord(turn=data, response=response)


@dataclass(frozen=True)
class VerifiedEventEvidence:
    inputs: VerifiedEventResearchInputs
    record: EventEvidenceRecord
    proof: RecordedEventTurnProof


async def verify_event_evidence(
    run: ResearchRun, services: EventResearchServices
) -> VerifiedEventEvidence:
    inputs = inputs_for(run, services)
    materials = evidence_materials(inputs)
    proof = await verify_event_turn(
        run,
        stage=ResearchStage.EVIDENCE,
        slot=EVIDENCE_SLOT,
        binding=make_event_binding(inputs, EVIDENCE_SLOT, materials),
        prompt=event_prompt(EVIDENCE_SLOT, materials),
        executions=services.executions,
        cassettes=services.cassettes,
        session_logs=services.session_logs,
        workspace_path=services.workspace_path,
        preset=services.preset,
    )
    data = turn_data(
        proof.execution.model_dump(mode="json"),
        RecordedModelTurn(
            proof.result,
            proof.execution.cassette_id,
            proof.execution.input_sha256,
        ),
    )
    record = evidence_record(data, inputs)
    if canonical(run.checkpoint.get("event_evidence")) != canonical(record.model_dump(mode="json")):
        raise invalid("event_evidence_business_original_mismatch")
    return VerifiedEventEvidence(inputs, record, proof)


class EventEvidenceStage:
    def __init__(self, services: EventResearchServices) -> None:
        self.services = services

    async def resume(self, context: StageContext) -> StageResult:
        return await self.execute(context)

    async def execute(self, context: StageContext) -> StageResult:
        if context.run.stage is not ResearchStage.EVIDENCE:
            raise invalid("event_evidence_stage_invalid")
        inputs = inputs_for(context.run, self.services)
        recorded = await complete_turn(
            context, self.services, inputs, EVIDENCE_SLOT, evidence_materials(inputs)
        )
        data = turn_data(
            mapping(context.run.checkpoint.get("model_turns")).get(EVIDENCE_SLOT), recorded
        )
        record = evidence_record(data, inputs)
        context.save_checkpoint(
            {
                **context.run.checkpoint,
                "event_evidence": json_object(record.model_dump(mode="json")),
            }
        )
        return StageResult(context.run.checkpoint)
