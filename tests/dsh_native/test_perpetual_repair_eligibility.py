"""Synthetic paid-dispatch boundary; real runtime method, stub native backend."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apps.hub_worker.research import (
    DurableResearchWorker,
    _error_provenance,  # pyright: ignore[reportPrivateUsage]
    _is_preparation_pending,  # pyright: ignore[reportPrivateUsage]
    _PendingTerminalFailure,  # pyright: ignore[reportPrivateUsage]
)
from packages.contracts_py.decision_hub_contracts import (
    DshSessionAccepted,
    DshSessionSubmit,
    ResearchSessionRequest,
)
from packages.kernel.decision_hub_kernel.application.dsh_sessions import DshSessionLinkService
from packages.kernel.decision_hub_kernel.application.research_observability import (
    ResearchObservabilityService,
)
from packages.kernel.decision_hub_kernel.application.research_request_identity import (
    research_request_hash,
)
from packages.kernel.decision_hub_kernel.application.run import RunService
from packages.kernel.decision_hub_kernel.persistence.db import RunEventRecord
from packages.kernel.decision_hub_kernel.ports.research_synthesis_protocol import (
    DECISION_OUTPUT_SCHEMA_REF,
    LEGACY_OUTPUT_SCHEMA_REF,
    V2_DECISION_OUTPUT_SCHEMA_REF,
    V3_DECISION_OUTPUT_SCHEMA_REF,
)
from packages.kernel.decision_hub_kernel.ports.runtime import AgentExecutionError
from packages.runtime_adapters.dsh_runtime.client import DshSdkNotification
from packages.runtime_adapters.dsh_runtime.perpetual_attestation import (
    extract_attested_perpetual_synthesis_captures,
)
from packages.runtime_adapters.dsh_runtime.perpetual_profile import build_perpetual_repair_prompt
from packages.runtime_adapters.dsh_runtime.profile import build_synthesis_tool_repair_prompt
from packages.runtime_adapters.dsh_runtime.web_runtime import DshWebResearchRuntime
from tests.contracts.test_d2_candidate_contract import body_ref, review_request
from tests.dsh_native.test_dsh_web_runtime import _database  # pyright: ignore[reportPrivateUsage]
from tests.dsh_native.test_evidence_only_request_boundary import (
    NOW,
    _request,  # pyright: ignore[reportPrivateUsage]
)


class DispatchHarness:
    """Fake irreversible edges; actual _repair_synthesis makes the decisions."""

    def __init__(self, schema: str):
        self.request = _request().model_copy(update={"output_schema_ref": schema})
        self.request.execution_budget.max_structured_repairs = 3
        sid, rid = DshSessionLinkService.deterministic_ids(self.request.run_id, "b" * 64, 1)
        self.initial = DshSessionSubmit(
            schema_version="dsh-session-submit.v1",
            run_id=self.request.run_id,
            request_hash="b" * 64,
            deterministic_session_id=sid,
            deterministic_request_id=rid,
            workspace_ref="decision-hub://workspace/default",
            prompt_ref="hub://test/1",
            agent_preset="decision-research",
            permission_ref="decision-hub://permissions/research-only",
            deadline_at=self.request.deadline_at,
            max_tool_calls=100,
            model_step_timeout_ms=600000,
            generation=1,
        )
        self.edges: list[str] = []
        self.value = object()
        self.runtime: Any = object.__new__(DshWebResearchRuntime)
        self.runtime._task_anchor = ContextVar[Any]("synthetic-anchor", default=None)
        self.runtime._task_anchor.set(SimpleNamespace(bundle_hash="a" * 64))
        self.runtime._prepare_v2_turn = self.prepare
        self.runtime._durable_accepted = self.not_accepted
        self.runtime._retry_host_call = self.retry
        self.runtime._wait_for_result = self.result
        self.runtime.links = SimpleNamespace(accepted=self.accepted)
        self.runtime.client = SimpleNamespace(submit=self.submit)

    def not_accepted(self, _submit: DshSessionSubmit) -> None:
        return None

    def accepted(self, *_a: Any, **_k: Any) -> None:
        self.edges.append("accepted")

    def track(self, _submit: DshSessionSubmit) -> None:
        self.edges.append("track_submission")

    async def prepare(
        self, request: ResearchSessionRequest, _readiness: Any, _version: str, **kwargs: Any
    ) -> SimpleNamespace:
        self.edges.append("prepare")
        assert kwargs["repair_errors"][0]["type"] == "structured_output_invalid"
        sid, rid = DshSessionLinkService.deterministic_ids(request.run_id, "b" * 64, 2)
        submit = self.initial.model_copy(
            update={
                "generation": 2,
                "deterministic_session_id": sid,
                "deterministic_request_id": rid,
            }
        )
        return SimpleNamespace(request=request, submit=submit)

    async def retry(self, call: Callable[[], Awaitable[Any]], **_kwargs: Any) -> Any:
        return await call()

    async def submit(self, payload: DshSessionSubmit) -> DshSessionAccepted:
        self.edges.append("client.submit")
        return DshSessionAccepted(
            schema_version="dsh-session-accepted.v1",
            run_id=payload.run_id,
            dsh_session_id=payload.deterministic_session_id,
            accepted_at=NOW,
            generation=payload.generation,
        )

    async def result(self, _request: ResearchSessionRequest, _submit: DshSessionSubmit) -> object:
        self.edges.append("wait_result")
        return self.value

    async def invoke(self):
        return await self.runtime._repair_synthesis(
            self.request,
            self.initial,
            SimpleNamespace(),
            runtime_version="synthetic",
            validation_errors=[
                {
                    "loc": [],
                    "type": "structured_output_invalid",
                    "msg": (
                        "Perpetual synthesis requires its own successful "
                        "attested native Tool result"
                    ),
                }
            ],
            allowed_evidence_ids=["synthetic-original-evidence"],
            track_submission=self.track,
        )


@pytest.mark.parametrize("schema", [V2_DECISION_OUTPUT_SCHEMA_REF, V3_DECISION_OUTPUT_SCHEMA_REF])
async def test_perpetual_auto_repair_stops_before_any_preparation_or_dispatch(
    schema: str, tmp_path: Path
):
    harness = DispatchHarness(schema)
    try:
        with pytest.raises(AgentExecutionError) as caught:
            await harness.invoke()
        assert caught.value.error_code == "research_perpetual_repair_unsupported"
        assert caught.value.retryable is False
        assert caught.value.origin == "orchestration"
        assert harness.edges == []
    finally:
        (tmp_path / "actual-dispatch-edges.json").write_text(
            json.dumps(harness.edges), encoding="utf-8"
        )


@pytest.mark.parametrize(
    "schema", [LEGACY_OUTPUT_SCHEMA_REF, "research-session-result.v1", DECISION_OUTPUT_SCHEMA_REF]
)
async def test_other_protocols_keep_the_actual_same_session_repair_dispatch(schema: str):
    harness = DispatchHarness(schema)
    assert await harness.invoke() is harness.value
    assert harness.edges == [
        "prepare",
        "track_submission",
        "client.submit",
        "accepted",
        "wait_result",
    ]


def test_historical_perpetual_template_remains_a_pure_compatible_producer():
    request = _request()
    errors = [{"loc": [], "type": "structured_output_invalid", "msg": "Synthetic prior result"}]
    expected = build_perpetual_repair_prompt(
        request, errors, ["old-evidence"], {"original": "offline"}
    )
    actual = build_synthesis_tool_repair_prompt(
        request, "old-root", errors, ["old-evidence"], perpetual_materials={"original": "offline"}
    )
    assert actual == expected
    assert "Before a successful prepare, correct the complete draft." in actual
    assert "No acquisition, new review, delegation or new Run is authorized." in actual


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _unreviewed_wrapper(candidate: Any, packet: Any, binding: Any) -> dict[str, Any]:
    text = _canonical
    candidate_json, packet_json = text(candidate), text(packet)

    def digest(value: str) -> str:
        return hashlib.sha256(value.encode()).hexdigest()

    return dict(
        schema_version="decision-hub-synthesis-tool-result.v3",
        candidate=candidate,
        review_request=packet,
        review_gate=dict(
            schema_version="decision-hub-final-review-gate.v3",
            status="unreviewed",
            reason="review_attempt_used",
            binding=binding,
            candidate_json=candidate_json,
            candidate_sha256=digest(candidate_json),
            review_request_json=packet_json,
            review_request_sha256=digest(packet_json),
            freeze_call_id=None,
            freeze_seq=None,
            review_receipt_hash=None,
            review_call_id=None,
        ),
    )


def _old_unreviewed_fixture() -> tuple[list[DshSdkNotification], str, ResearchSessionRequest]:
    packet: dict[str, Any] = review_request()
    candidate: dict[str, Any] = packet["synthesis"]
    run_id = "synthetic-old-unreviewed"
    request = _request().model_copy(
        update={"run_id": run_id, "request_id": "research-request:" + run_id}
    )
    request.evidence_requirements[0].importance = "soft"
    request_hash = research_request_hash(request)
    candidate["request_id"] = request.request_id
    packet["synthesis_ref"] = body_ref("synthesis", candidate)
    sid, rid = DshSessionLinkService.deterministic_ids(run_id, request_hash, 2)
    binding = dict(
        runId=run_id, requestHash=request_hash, sessionId=sid, requestId=rid, generation=2
    )
    wrapper = _unreviewed_wrapper(candidate, packet, binding)

    at = int(datetime.fromisoformat(candidate["as_of"].replace("Z", "+00:00")).timestamp() * 1000)

    def event(seq: int, kind: str, data: dict[str, Any]) -> DshSdkNotification:
        return DshSdkNotification(
            "session.event",
            {"sessionId": sid, "event": {"seq": seq, "time": at, "type": kind, "data": data}},
        )

    rows = [
        event(1, "user/message", {"source": {"kind": "user", "rpcId": rid}}),
        event(
            2,
            "tool/call",
            {
                "callId": "legacy-submit",
                "name": "decision_hub_synthesis_submit",
                "arguments": {"candidate": candidate, "review_request": packet},
            },
        ),
        event(3, "tool/result", {"callId": "legacy-submit", "value": wrapper}),
    ]
    return rows, sid, request


def test_old_v2_fullpacket_unreviewed_gen2_consumer_stays_low_privilege():
    rows, sid, request = _old_unreviewed_fixture()
    captures = extract_attested_perpetual_synthesis_captures(
        rows, expected_session_id=sid, request=request
    )
    assert len(captures) == 1 and captures[0].authorization is None
    assert captures[0].review_call_id is None


def test_old_unreviewed_packet_passes_generic_repair_tool_filter_and_mapper_without_approval():
    from packages.runtime_adapters.dsh_runtime.client import DshSdkRun
    from packages.runtime_adapters.dsh_runtime.result_mapper import map_session_result_with_witness
    from packages.runtime_adapters.dsh_runtime.web_runtime import (
        _validate_repair_tool_boundary,  # pyright: ignore[reportPrivateUsage]
    )

    rows, sid, request = _old_unreviewed_fixture()
    _validate_repair_tool_boundary(tuple(rows), after_seq=1)
    run = DshSdkRun(sid, "", "completed", (), tuple(rows), None)
    mapped = map_session_result_with_witness(
        run,
        request,
        [],
        runtime_version="synthetic-old",
        profile_ref="decision-research.web.synthetic",
        started_at=NOW,
        finished_at=NOW,
    )
    assert mapped.perpetual_synthesis is not None
    assert mapped.perpetual_synthesis.authorization is None
    assert mapped.result.synthesis_failure_code is None


async def test_unsupported_error_preserves_original_context_and_worker_records_specific_failure(
    tmp_path: Path,
):
    harness = DispatchHarness(V2_DECISION_OUTPUT_SCHEMA_REF)
    original = AgentExecutionError(
        "structured_output_invalid",
        "Synthetic missing capture",
        cause_code="perpetual_synthesis_capture_missing",
    )
    try:
        raise original
    except AgentExecutionError:
        with pytest.raises(AgentExecutionError) as caught:
            await harness.invoke()
    error = caught.value
    assert error.__context__ is original
    assert _is_preparation_pending(error, "execute") is False
    assert _error_provenance(error).retryable is False
    database = _database(tmp_path / "synthetic-worker.sqlite3")
    runs = RunService(database, clock=lambda: NOW)
    run_id, _ = runs.create("synthetic-repair-rejection")
    assert runs.claim_for_execution(run_id, worker_id="synthetic-worker", lease_seconds=60)
    worker: Any = object.__new__(DurableResearchWorker)
    worker.database, worker.runs = database, runs
    worker.worker_id, worker.clock = "synthetic-worker", lambda: NOW
    worker.terminal_projection_wait_seconds = 1
    worker.observability = ResearchObservabilityService(database, clock=worker.clock)

    def ignore_evaluation(_run_id: str) -> None:
        pass

    worker._evaluate_terminal_safely = ignore_evaluation
    worker._pending_terminal_failure = _PendingTerminalFailure(
        "synthetic-repair-rejection", run_id, error, error.error_code, "execute", False, None
    )
    report = await worker._flush_terminal_failure()
    assert (
        report.status == "failed" and report.error_code == "research_perpetual_repair_unsupported"
    )
    assert report.recorded_in_database is True
    saved = database.get_run_record(run_id)
    assert saved is not None and saved.status == "failed"
    assert saved.error_code == "research_perpetual_repair_unsupported" and saved.lease_owner is None
    timeline = database.get_timeline(run_id)
    failed = [row for row in timeline if row.event_type == "research.agentic.failed"]
    assert len(failed) == 1
    with database.session() as session:
        row = (
            session.query(RunEventRecord)
            .filter_by(run_id=run_id, event_type="research.agentic.failed")
            .one()
        )
        assert json.loads(row.payload_json)["error_code"] == saved.error_code
