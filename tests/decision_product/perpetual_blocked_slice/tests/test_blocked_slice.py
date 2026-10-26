"""Recorded actual13 admission boundary, not a full native-auth/business replay."""

import hashlib
import json
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, cast

import pytest

from packages.contracts_py.decision_hub_contracts import (
    ResearchSessionRequest,
    ResearchSessionResult,
    ResearchTraceEvent,
)
from packages.kernel.decision_hub_kernel.application import (
    research_graph_binding as binding,
)
from packages.kernel.decision_hub_kernel.ports.research_observation import (
    ObservedResearchResult,
)
from packages.kernel.decision_hub_kernel.ports.runtime import AgentExecutionError
from packages.orchestration.langgraph.state.research import AgenticResearchState

HERE = Path(__file__).resolve().parents[1]


def ignore(*_args: object, **_kwargs: object) -> None:
    return None


@contextmanager
def session():
    connection = SimpleNamespace(
        connection=SimpleNamespace(
            driver_connection=SimpleNamespace(in_transaction=True)
        ),
        exec_driver_sql=ignore,
    )
    yield SimpleNamespace(connection=lambda: connection, scalar=ignore)


def recorded_case():
    raw = (HERE / "fixtures/round.original.json").read_text(encoding="utf-8")
    receipt = binding.ResearchGraphRoundAdmissionV2.model_validate_json(raw)
    proof = json.loads((HERE / "fixtures/state-provenance.json").read_bytes())
    row = proof["original_rows"]["research_graph_round:1"]["metadata"]
    reference = binding.GraphRoundAdmissionRef.model_validate_json(
        json.dumps(
            {
                "row": {
                    "output_id": row["output_id"],
                    "payload_hash": row["payload_hash"],
                    "role": row["role"],
                    "schema_version": row["schema_version"],
                    "recorded_at": row["created_at"].replace(" ", "T") + "Z",
                }
            }
        )
    )
    frozen = binding.FrozenGraphRound(
        reference, receipt, cast(AgenticResearchState, receipt.projected_state)
    )
    task = json.loads((HERE / "fixtures/task.original.json").read_bytes())
    request = ResearchSessionRequest.model_validate(task["request"])
    result = ResearchSessionResult.model_validate(
        receipt.projected_state["latest_result"]
    )
    observed = ObservedResearchResult(
        result=result, observation_ref=receipt.observation_ref
    )
    return request, observed, frozen


def branch_graph(
    module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    *,
    alternate_failure: bool = False,
    failure_code: str | None = None,
    admit_error: BaseException | None = None,
):
    request, observed, frozen = recorded_case()
    if alternate_failure:
        # Synthetic alternate admitted output: the actual13 originals remain
        # unchanged. It proves cause propagation is not English-text matching.
        result = observed.result.model_copy(
            update={
                "synthesis_failure_code": failure_code,
                "stop_reason": observed.result.stop_reason.model_copy(
                    update={
                        "detail": "A different server-authenticated evidence-only fallback."
                    }
                ),
            }
        )
        projected = {**frozen.state, "latest_result": result.model_dump(mode="json")}
        raw = frozen.receipt.model_dump(mode="json")
        raw.update(
            projected_state=projected,
            state_hash=hashlib.sha256(
                json.dumps(
                    projected, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode()
            ).hexdigest(),
        )
        receipt = binding.ResearchGraphRoundAdmissionV2.model_validate_json(
            json.dumps(raw)
        )
        frozen = binding.FrozenGraphRound(
            frozen.reference, receipt, cast(AgenticResearchState, projected)
        )
        observed = observed.model_copy(update={"result": result})
    calls: list[int] = []
    events: list[ResearchTraceEvent] = []
    admissions: list[str] = []

    def prepare(_s: object, state: AgenticResearchState, _owner: str | None):
        return True, state

    def quality(*_args: object) -> bool:
        return False

    monkeypatch.setattr(
        module,
        "prepare_graph_state_in_session",
        prepare,
    )
    monkeypatch.setattr(module, "read_graph_recipe_selection_in_session", ignore)
    monkeypatch.setattr(module, "is_quality_graph_in_session", quality)

    # The slow full authenticator is a deliberate boundary here. Its exact
    # recorded typed output is reused; original SelectedGraph tests cover it.
    def admit(*args: object, **kwargs: Any):
        assert kwargs["observed"] == observed
        assert kwargs["previous"] is None
        admissions.append(kwargs["run_id"])
        if admit_error is not None:
            raise admit_error
        return frozen

    monkeypatch.setattr(module, "admit_observed_round_in_session", admit)

    def reread(*_args: object, **_kwargs: object):
        return frozen

    monkeypatch.setattr(binding, "read_graph_round_in_session", reread)

    async def execute(req: ResearchSessionRequest, **_: object):
        calls.append(req.current_round)
        return observed

    async def emit(event: ResearchTraceEvent):
        events.append(event)

    runtime = SimpleNamespace(execute_observed=execute)
    database = SimpleNamespace(session=session)
    graph = module.build_agentic_research_graph(
        runtime,
        SimpleNamespace(database=database),
        trace_sink=SimpleNamespace(emit=emit),
        expected_lease_owner="eth4h-private-research",
        execution_clock=lambda: datetime(2026, 10, 26, 15, 9, 54, tzinfo=UTC),
    )
    return (
        graph,
        module.initial_research_state(request),
        calls,
        events,
        admissions,
        observed,
        frozen,
    )


@pytest.mark.asyncio
async def test_recorded_negative_uncommitted_slice_stops_with_specific_error(
    graph_module: ModuleType, monkeypatch: pytest.MonkeyPatch
):
    graph, state, calls, events, admissions, observed, frozen = branch_graph(
        graph_module, monkeypatch
    )
    with pytest.raises(AgentExecutionError) as stopped:
        await graph.ainvoke(state)
    assert stopped.value.error_code == "research_perpetual_synthesis_uncommitted"
    assert stopped.value.cause_code == "structured_output_invalid"
    assert stopped.value.origin == "orchestration" and stopped.value.retryable is False
    assert calls == [1] and len(admissions) == 1
    assert not any("Round 2" in event.summary for event in events)
    assert observed.result.status == "degraded"
    assert observed.result.stop_reason.remaining_hard_gaps == [
        "crypto_spot_confirmation"
    ]
    assert frozen.receipt.selected_synthesis_observation_ref is None
    assert frozen.receipt.selected_mapping_generation is None


@pytest.mark.parametrize("failure_code", ["research_semantic_payload_invalid", None])
@pytest.mark.asyncio
async def test_other_admitted_fallback_never_enters_unsupported_round_two(
    graph_module: ModuleType, monkeypatch: pytest.MonkeyPatch, failure_code: str | None
):
    graph, state, calls, events, admissions, _, _ = branch_graph(
        graph_module, monkeypatch, alternate_failure=True, failure_code=failure_code
    )
    with pytest.raises(AgentExecutionError) as stopped:
        await graph.ainvoke(state)
    assert stopped.value.error_code == "research_perpetual_synthesis_uncommitted"
    assert stopped.value.cause_code == failure_code
    assert stopped.value.retryable is False
    assert "A different server-authenticated evidence-only fallback." in str(
        stopped.value
    )
    assert calls == [1] and len(admissions) == 1
    assert not any("Round 2" in event.summary for event in events)


@pytest.mark.parametrize(
    "reason", ["run_lease_owner_changed", "research_graph_original_changed"]
)
@pytest.mark.asyncio
async def test_admission_fence_failure_is_preserved_before_uncommitted_classification(
    graph_module: ModuleType, monkeypatch: pytest.MonkeyPatch, reason: str
):
    denied = PermissionError(reason)
    graph, state, calls, _, admissions, _, _ = branch_graph(
        graph_module, monkeypatch, admit_error=denied
    )
    with pytest.raises(PermissionError) as stopped:
        await graph.ainvoke(state)
    assert stopped.value is denied
    assert calls == [1] and len(admissions) == 1
