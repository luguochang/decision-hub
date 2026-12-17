"""三视角事件条件预测与纯候选；不生成普通ForecastAggregate或发布记录。"""

from dataclasses import dataclass

from packages.core_v3.feature_store.consensus_models import digest
from packages.core_v3.forecast.causal_graph import evaluate_causal_graph
from packages.core_v3.forecast.event_plan import build_event_plan
from packages.core_v3.forecast.event_probability import build_event_forecast
from packages.core_v3.forecast.event_probability_models import EventForecast
from packages.core_v3.research.dsh_wire import json_object
from packages.core_v3.research.event_research_bindings import (
    EVENT_ROLES,
    event_prompt,
    forecast_materials,
    make_event_binding,
)
from packages.core_v3.research.event_research_models import (
    EventForecastRecord,
    EventForecastResponse,
    EventResearchServices,
    EventTurnData,
    VerifiedEventResearchInputs,
)
from packages.core_v3.research.event_research_turns import (
    VerifiedEventEvidence,
    complete_turn,
    inputs_for,
    turn_data,
    verify_event_evidence,
)
from packages.core_v3.research.event_turn_proof import RecordedEventTurnProof, verify_event_turn
from packages.core_v3.research.event_turn_segments import ancestors, completed_owner
from packages.core_v3.research.model_turn_models import RecordedModelTurn, canonical, invalid
from packages.core_v3.research.model_turn_store import mapping
from packages.core_v3.research.runner_types import StageContext, StageResult
from packages.core_v3.research.state_machine import ResearchRun, ResearchStage


def forecast_record(
    data: EventTurnData, inputs: VerifiedEventResearchInputs, role: str
) -> EventForecastRecord:
    response = EventForecastResponse.model_validate_json(canonical(data.original_response))
    if (
        response.view.role != role
        or not response.view.source_ids
        or not set(response.view.source_ids) <= set(inputs.source_texts)
    ):
        raise invalid("event_forecast_role_or_source_invalid")
    return EventForecastRecord(turn=data, response=response)


@dataclass(frozen=True)
class VerifiedEventForecast:
    inputs: VerifiedEventResearchInputs
    evidence: VerifiedEventEvidence
    forecast: EventForecast
    records: tuple[EventForecastRecord, ...]
    proofs: tuple[RecordedEventTurnProof, ...]
    owner_attempt_id: str


def _marker(
    inputs: VerifiedEventResearchInputs, evidence: VerifiedEventEvidence, owner: str
) -> dict[str, object]:
    return {
        "attempt_id": owner,
        "inputs_sha256": inputs.input_sha256,
        "evidence_sha256": digest(evidence.record.model_dump(mode="json")),
    }


async def verify_event_forecast(
    run: ResearchRun, services: EventResearchServices
) -> VerifiedEventForecast:
    evidence = await verify_event_evidence(run, services)
    inputs = evidence.inputs
    owner = completed_owner(run, ResearchStage.FORECAST, services.executions)
    marker = mapping(run.checkpoint.get("event_forecast_round"))
    root_owner = marker.get("attempt_id")
    if not isinstance(root_owner, str) or root_owner not in ancestors(
        run, ResearchStage.FORECAST, owner, services.executions
    ):
        raise invalid("event_forecast_round_owner_invalid")
    if marker != _marker(inputs, evidence, root_owner):
        raise invalid("event_forecast_round_inputs_invalid")
    saved = mapping(run.checkpoint.get("event_forecast_views"))
    if set(saved) != set(EVENT_ROLES):
        raise invalid("event_forecast_views_incomplete")
    materials = forecast_materials(inputs, evidence.record)
    proofs: list[RecordedEventTurnProof] = []
    records: list[EventForecastRecord] = []
    for role in EVENT_ROLES:
        slot = "event:forecast:" + role
        proof = await verify_event_turn(
            run,
            stage=ResearchStage.FORECAST,
            slot=slot,
            binding=make_event_binding(inputs, slot, materials),
            prompt=event_prompt(slot, materials),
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
        record = forecast_record(data, inputs, role)
        if canonical(saved[role]) != canonical(record.model_dump(mode="json")):
            raise invalid("event_forecast_business_original_mismatch")
        proofs.append(proof)
        records.append(record)
    all_results = [evidence.proof.result, *(proof.result for proof in proofs)]
    if (
        len({result.session_id for result in all_results}) != 4
        or len({result.request_id for result in all_results}) != 4
    ):
        raise invalid("event_research_sessions_not_independent")
    derived = build_event_forecast(
        inputs.configuration.pack.partition, tuple(record.response.view for record in records)
    )
    return VerifiedEventForecast(inputs, evidence, derived, tuple(records), tuple(proofs), owner)


class EventForecastStage:
    def __init__(self, services: EventResearchServices) -> None:
        self.services = services

    async def resume(self, context: StageContext) -> StageResult:
        return await self.execute(context)

    async def execute(self, context: StageContext) -> StageResult:
        if context.run.stage is not ResearchStage.FORECAST:
            raise invalid("event_forecast_stage_invalid")
        evidence = await verify_event_evidence(context.run, self.services)
        inputs = evidence.inputs
        marker = context.run.checkpoint.get("event_forecast_round")
        if marker is not None:
            old = mapping(marker).get("attempt_id")
            if (
                not isinstance(old, str)
                or old
                not in ancestors(
                    context.run,
                    ResearchStage.FORECAST,
                    context.attempt_id,
                    self.services.executions,
                )
                or marker != _marker(inputs, evidence, old)
            ):
                raise invalid("event_forecast_saved_round_mismatch")
        else:
            context.save_checkpoint(
                {
                    **context.run.checkpoint,
                    "event_forecast_round": json_object(
                        _marker(inputs, evidence, context.attempt_id)
                    ),
                }
            )
        materials = forecast_materials(inputs, evidence.record)
        for role in EVENT_ROLES:
            slot = "event:forecast:" + role
            result = await complete_turn(context, self.services, inputs, slot, materials)
            data = turn_data(mapping(context.run.checkpoint.get("model_turns")).get(slot), result)
            record = forecast_record(data, inputs, role)
            context.save_checkpoint(
                {
                    **context.run.checkpoint,
                    "event_forecast_views": {
                        **mapping(context.run.checkpoint.get("event_forecast_views", {})),
                        role: json_object(record.model_dump(mode="json")),
                    },
                }
            )
        return StageResult(context.run.checkpoint)


class EventPlanStage:
    def __init__(self, services: EventResearchServices) -> None:
        self.services = services

    async def resume(self, context: StageContext) -> StageResult:
        return await self.execute(context)

    async def execute(self, context: StageContext) -> StageResult:
        if (
            context.run.stage is not ResearchStage.PLAN
            or context.get_attempt(context.attempt_id).status != "executing"
        ):
            raise invalid("event_plan_stage_invalid")
        forecast = await verify_event_forecast(context.run, self.services)
        causal = evaluate_causal_graph(
            forecast.inputs.configuration.pack.template, (), (), cutoff=context.run.as_of
        )
        plan = build_event_plan(forecast.forecast, causal, forecast.inputs.manifest.target)
        value = {
            "attempt_id": context.attempt_id,
            "forecast_attempt_id": forecast.owner_attempt_id,
            "inputs_sha256": forecast.inputs.input_sha256,
            "plan": plan.model_dump(mode="json"),
        }
        context.save_checkpoint({**context.run.checkpoint, "event_plan": json_object(value)})
        return StageResult(context.run.checkpoint)
