"""Four private original-chain controls; synthetic lifecycle, no paid model."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from apps.hub_api.native_conversation_census_routes import native_conversation_census_router
from packages.contracts_py.decision_hub_contracts import (
    DshSessionCompletion,
    ResearchSynthesisCandidate,
)
from packages.contracts_py.decision_hub_contracts.generated.provider_input import (
    ResearchProviderInputRef,
)
from packages.kernel.decision_hub_kernel.application.dsh_sessions import DshSessionLinkService
from packages.kernel.decision_hub_kernel.application.model_dispatch import ModelDispatchService
from packages.kernel.decision_hub_kernel.application.native_conversation_census import (
    NativeConversationCensusService,
    read_native_census_in_session,
    role,
    validate_census,
)
from packages.kernel.decision_hub_kernel.application.provider_input_receipts import (
    ProviderInputReceiptService,
    sha,
    tool_arguments_json,
)
from packages.kernel.decision_hub_kernel.application.research_context import build_task_policy
from packages.kernel.decision_hub_kernel.application.research_provider_usage import (
    _declared_children,
    read_provider_run_usage_in_session,
    verify_provider_usage_census_in_session,
)
from packages.kernel.decision_hub_kernel.application.research_publication_binding import (
    read_mapped_observation,
    read_transport_observation,
)
from packages.kernel.decision_hub_kernel.application.research_quality_sidecar import (
    USAGE_PROOF_VERSION,
    _requires_native_census,
)
from packages.kernel.decision_hub_kernel.application.research_request_identity import (
    research_request_hash,
)
from packages.kernel.decision_hub_kernel.persistence.db import (
    RunRecord,
    RunRoleOutputRecord,
    utcnow,
)
from packages.kernel.decision_hub_kernel.ports.native_conversation_census import (
    NativeConversationCensusV1,
)
from tests.dsh_native.test_model_dispatch_v2 import _payload
from tests.dsh_native.test_provider_input_receipts import _mapped, finish
from tests.dsh_native.test_provider_input_receipts import active as active_fixture
from tests.dsh_native.test_provider_review_delivery import active as active
from tests.dsh_native.test_provider_review_delivery import inputs as inputs
from tests.dsh_native.test_provider_review_delivery import inputs as review_inputs_fixture
from tests.orchestration.test_agentic_research_graph import _causal_case, _horizons
from tests.research.test_full_method_v2_bundle import (
    forbid_external_connections as forbid_external_connections,
)

pytestmark = pytest.mark.usefixtures("forbid_external_connections")


@pytest.fixture
def usage_active(tmp_path, request):
    maker = review_inputs_fixture.__wrapped__(tmp_path, request)
    prepared = next(maker)
    # This fixture narrows full-Task evidence requirements before preparation.
    # Register the matching round policy before any immutable execution exists.
    policy = build_task_policy(
        research_mode=prepared.request.research_mode or "current_decision",
        requirements=prepared.request.evidence_requirements,
        created_at=prepared.now,
        max_evidence_rounds=prepared.request.execution_budget.max_evidence_rounds,
    )
    policy_ref = f"{policy.policy_id}.{policy.policy_version}:{policy.content_hash[:16]}"
    request_value = prepared.request.model_copy(update={"task_policy_ref": policy_ref})
    digest = research_request_hash(request_value)
    session_id, request_id = DshSessionLinkService.deterministic_ids(request_value.run_id, digest)
    prepared = replace(
        prepared,
        request=request_value,
        submit=prepared.submit.model_copy(
            update={
                "request_hash": digest,
                "deterministic_session_id": session_id,
                "deterministic_request_id": request_id,
            }
        ),
    )
    active_generator = active_fixture.__wrapped__(prepared)
    try:
        yield next(active_generator)
    finally:
        active_generator.close()
        maker.close()


def controls(session_id, turns=1):
    result = []
    for turn in range(turns):
        for kind, extra in (
            ("turn/start", {}),
            ("step/start", {"step": 0}),
            ("step/end", {"step": 0}),
            ("turn/end", {"reason": {"kind": "completed"}}),
        ):
            seq = len(result)
            result.append(
                {
                    "method": "session.event",
                    "payload": {
                        "sessionId": session_id,
                        "event": {
                            "type": kind,
                            "seq": seq,
                            "time": 1_000 + seq,
                            "data": {"turn": turn, **extra},
                        },
                    },
                }
            )
    return result


def census(payload, *, child=None):
    members = [(payload.root_session_id, None, 1)]
    if child is not None:
        members.append((child, payload.root_session_id, 2))
    sessions = []
    for session_id, parent, turns in members:
        events = controls(session_id, turns)
        encoded = tool_arguments_json(events)
        sessions.append(
            dict(
                session_id=session_id,
                parent_session_id=parent,
                lifecycle_id="lifecycle:" + session_id,
                birth_status="observed",
                first_live_seq=0,
                native_first_seq=0,
                native_last_seq=len(events) - 1,
                settled=True,
                terminal_seq=len(events) - 1,
                terminal_kind="completed",
                capture_status="complete",
                missing_codes=[],
                events_json=encoded,
                events_sha256=sha(encoded),
            )
        )
    body = dict(
        schema_version="decision-hub-native-conversation-census.v1",
        registry_epoch_id="controlled-independent-registry",
        run_id=payload.run_id,
        generation=payload.generation,
        root_session_id=payload.root_session_id,
        request_hash=payload.request_hash,
        plugin_build_hash=payload.plugin_build_hash,
        registry_status="complete",
        observer_installed_before_root_birth=True,
        registered_session_ids=[item[0] for item in members],
        missing_codes=[],
        sessions=sessions,
        proof_scope="official_session_native_events",
        model_understanding_verified=False,
        budget_qualified=False,
        financial_qualified=False,
    )
    return rehash(body)


def rehash(body):
    body["census_sha256"] = sha(
        tool_arguments_json({key: value for key, value in body.items() if key != "census_sha256"})
    )
    return NativeConversationCensusV1.model_validate(body)


def test_native_projection_counts_repair_turns_and_rejects_corruption():
    class Payload:
        run_id, generation, root_session_id = "run-private", 1, "dsh-root"
        request_hash, plugin_build_hash = "1" * 64, "2" * 64

    value = census(Payload(), child="independent-child")
    counts, _ = validate_census(value)
    assert counts == {"dsh-root": 1, "independent-child": 2}
    # Reset step=0 on a repair turn is not a duplicate native dispatch.
    bad = value.model_dump(mode="json")
    bad["sessions"][1]["events_json"] += " "
    with pytest.raises(ValueError, match="projection_invalid"):
        validate_census(rehash(bad))
    bad = value.model_dump(mode="json")
    bad["sessions"][1]["parent_session_id"] = "independent-child"
    with pytest.raises(ValueError, match="parent_invalid"):
        validate_census(rehash(bad))
    bad = value.model_dump(mode="json")
    bad["observer_installed_before_root_birth"] = False
    with pytest.raises(ValueError, match="registry_complete_invalid"):
        validate_census(rehash(bad))
    bad["registry_status"] = "unknown"
    bad["missing_codes"] = ["native_registry_observer_unavailable"]
    validate_census(rehash(bad))  # preserved unknown, not a zero-call success.
    events = controls("dsh-root")
    events.append(
        {
            "method": "session.event",
            "payload": {
                "sessionId": "dsh-root",
                "event": {
                    "type": "user/message",
                    "seq": 4,
                    "data": {
                        "source": {"kind": "subagent-settled", "senderSessionId": "omitted-child"},
                        "content": [{"type": "text", "text": "arbitrary-other-child"}],
                    },
                },
            },
        }
    )
    declared, unresolved = _declared_children(
        SimpleNamespace(
            dsh_session_id="dsh-root",
            events_json=tool_arguments_json(events),
        )
    )
    assert declared == {"omitted-child"} and not unresolved


def test_original_idempotence_restart_tamper_and_physical_read(active):
    prepared, payload = active
    value = census(payload)
    service = NativeConversationCensusService(prepared.database)
    saved = service.record(value)
    assert NativeConversationCensusService(prepared.database).record(value) == saved
    with prepared.database.session() as session:
        with pytest.raises(ValueError, match="physical_snapshot_required"):
            read_native_census_in_session(session, run_id=value.run_id, generation=1)
    prepared.database.engine.dispose()  # new native connection, same immutable DB bytes.
    with prepared.database.session() as session:
        connection = session.connection()
        connection.exec_driver_sql("BEGIN")
        native = connection.connection.driver_connection
        before = native.total_changes
        native.set_authorizer(lambda action, *_: 0 if action in {20, 21, 31} else 1)
        try:
            original, reference = read_native_census_in_session(
                session,
                run_id=value.run_id,
                generation=1,
            )
            assert original.census == value and reference == saved.reference
            assert native.in_transaction and native.total_changes == before
        finally:
            native.set_authorizer(None)
    changed = value.model_dump(mode="json")
    changed["registry_epoch_id"] = "different-real-intent"
    with pytest.raises(ValueError, match="conflict"):
        service.record(rehash(changed))
    with prepared.database.session() as session:
        row = session.get(RunRoleOutputRecord, saved.reference.output_id)
        row.payload_json += " "
    with prepared.database.session() as session:
        session.connection().exec_driver_sql("BEGIN")
        with pytest.raises(ValueError, match="original_changed"):
            read_native_census_in_session(session, run_id=value.run_id, generation=1)


def test_route_auth_and_cancelled_writer_never_commit(active):
    prepared, payload = active
    value = census(payload)

    def auth(key):
        if key != "private-controlled-host":
            raise HTTPException(401, "host_authentication_required")

    app = FastAPI()
    app.include_router(native_conversation_census_router(prepared.database, auth))
    path = f"/v1/dsh/sessions/{value.run_id}/native-conversation-censuses/1"
    with TestClient(app) as client:
        assert client.post(path, json=value.model_dump(mode="json")).status_code == 401
        assert (
            client.post(
                path[:-1] + "2",
                json=value.model_dump(mode="json"),
                headers={"X-Decision-Hub-Bridge-Key": "private-controlled-host"},
            ).status_code
            == 409
        )
    calls = 0

    def cancelled():
        nonlocal calls
        calls += 1
        if calls >= 4:  # after original preparation, inside the fresh writer.
            raise ValueError("research_provider_callback_lifetime_elapsed")

    with pytest.raises(ValueError, match="lifetime_elapsed"):
        NativeConversationCensusService(prepared.database).record(value, request_check=cancelled)
    with prepared.database.session() as session:
        assert (
            session.query(RunRoleOutputRecord)
            .filter_by(
                run_id=value.run_id,
                role=role(1),
            )
            .count()
            == 0
        )
        row = session.get(RunRecord, value.run_id)
        row.lease_owner = "changed-owner"
        row.lease_expires_at = utcnow() - timedelta(seconds=1)
    with pytest.raises(PermissionError):
        NativeConversationCensusService(prepared.database).record(value)
    with prepared.database.session() as session:
        assert (
            session.query(RunRoleOutputRecord)
            .filter_by(
                run_id=value.run_id,
                role=role(1),
            )
            .count()
            == 0
        )


def test_independent_child_original_complete_and_missing_finish_unknown(usage_active):
    prepared, payload = usage_active
    provider = ProviderInputReceiptService(prepared.database)
    root_input = provider.record_input(payload)
    provider.record_finish(finish(payload, root_input))
    child = "independent-repair-child"
    ModelDispatchService(prepared.database).bind(
        _payload(prepared).model_copy(
            update={
                "execution_session_id": child,
                "parent_session_id": payload.root_session_id,
            }
        )
    )
    previous = None
    for index in range(2):
        item = payload.model_copy(
            update={
                "execution_session_id": child,
                "parent_session_id": payload.root_session_id,
                "dispatch_id": f"child:{index}",
                "previous_input_ref": previous,
            }
        )
        original = provider.record_input(item)
        provider.record_finish(finish(item, original))
        previous = ResearchProviderInputRef(
            output_id=original.reference.output_id, payload_hash=original.reference.payload_hash
        )
    registered = census(payload, child=child)
    saved = NativeConversationCensusService(prepared.database).record(registered)
    candidate = ResearchSynthesisCandidate.model_validate(
        dict(
            schema_version="research-synthesis-candidate.v1",
            request_id=prepared.request.request_id,
            causal_case=_causal_case(
                thesis="Controlled native denominator.", unresolved_questions=[]
            ),
            horizons=_horizons(),
        )
    )
    mapped_ref = _mapped(
        prepared,
        candidate,
        {"candidate": candidate.model_dump(mode="json")},
        preceding_events=controls(payload.root_session_id),
    )
    with prepared.database.session() as session:
        session.connection().exec_driver_sql("BEGIN")
        mapped = read_mapped_observation(session, mapped_ref)
        reply = read_transport_observation(session, mapped.mapping_input_ref).reply
    DshSessionLinkService(prepared.database).complete(
        DshSessionCompletion(
            schema_version="dsh-session-completion.v1",
            run_id=payload.run_id,
            dsh_session_id=payload.root_session_id,
            generation=1,
            terminal_status="completed",
            last_seq=reply.last_seq,
            trace_ref=reply.trace_ref,
            result_ref=f"hub://runs/{payload.run_id}/result",
            result_hash=reply.result_hash,
            completed_at=reply.finished_at,
            error=None,
        ),
        authenticated_host=True,
    )
    with prepared.database.session() as session:
        session.connection().exec_driver_sql("BEGIN")
        result = read_provider_run_usage_in_session(session, mapped_ref=mapped_ref, as_of=utcnow())
        assert result.coverage_status == "complete" and result.expected_dispatches == 3
        assert result.total_tokens == 30 and result.cost_usd is None
        assert saved.reference in result.source_refs
        verify_provider_usage_census_in_session(session, result)
    # The independently persisted child steps cannot be replaced by observed
    # input counts or known root receipts when one child finish is missing.
    with prepared.database.session() as session:
        child_finish = next(
            item.finish_ref for item in result.dispatches if item.execution_session_id == child
        )
        session.delete(session.get(RunRoleOutputRecord, child_finish.output_id))
    with prepared.database.session() as session:
        session.connection().exec_driver_sql("BEGIN")
        unknown = read_provider_run_usage_in_session(session, mapped_ref=mapped_ref, as_of=utcnow())
        assert unknown.coverage_status == "incomplete"
        assert unknown.input_tokens is unknown.output_tokens is unknown.total_tokens is None
        assert unknown.cost_usd is None and unknown.covered_dispatches == 2


def test_missing_new_census_unknown_and_saved_legacy_proof_compatible(usage_active):
    prepared, payload = usage_active
    provider = ProviderInputReceiptService(prepared.database)
    recorded = provider.record_input(payload)
    provider.record_finish(finish(payload, recorded))
    candidate = ResearchSynthesisCandidate.model_validate(
        dict(
            schema_version="research-synthesis-candidate.v1",
            request_id=prepared.request.request_id,
            causal_case=_causal_case(
                thesis="Controlled root-only census.", unresolved_questions=[]
            ),
            horizons=_horizons(),
        )
    )
    mapped_ref = _mapped(
        prepared,
        candidate,
        {"candidate": candidate.model_dump(mode="json")},
        preceding_events=controls(payload.root_session_id),
    )
    with prepared.database.session() as session:
        session.connection().exec_driver_sql("BEGIN")
        mapped = read_mapped_observation(session, mapped_ref)
        reply = read_transport_observation(session, mapped.mapping_input_ref).reply
    DshSessionLinkService(prepared.database).complete(
        DshSessionCompletion(
            schema_version="dsh-session-completion.v1",
            run_id=payload.run_id,
            dsh_session_id=payload.root_session_id,
            generation=1,
            terminal_status="completed",
            last_seq=reply.last_seq,
            trace_ref=reply.trace_ref,
            result_ref=f"hub://runs/{payload.run_id}/result",
            result_hash=reply.result_hash,
            completed_at=reply.finished_at,
            error=None,
        ),
        authenticated_host=True,
    )
    old_saved_runtime = {}  # historical immutable sidecar has no v2 marker.
    new_saved_runtime = {"conversation_usage_proof_version": USAGE_PROOF_VERSION}
    assert not _requires_native_census(old_saved_runtime)
    assert _requires_native_census(new_saved_runtime)
    with pytest.raises(ValueError, match="proof_version_invalid"):
        _requires_native_census({"conversation_usage_proof_version": "unknown-protocol"})
    with prepared.database.session() as session:
        native = session.connection().connection.driver_connection
        session.connection().exec_driver_sql("BEGIN")
        before = native.total_changes
        at = utcnow()
        strict = read_provider_run_usage_in_session(session, mapped_ref=mapped_ref, as_of=at)
        assert strict.coverage_status == "incomplete" and strict.expected_dispatches is None
        assert strict.input_tokens is strict.output_tokens is strict.total_tokens is None
        assert strict.cost_usd is None
        assert "provider_native_lifecycle_census_missing" in strict.missing_codes
        verify_provider_usage_census_in_session(session, strict)
        # Only the stored legacy proof version selects the old computation;
        # ordinary new writes/readers require the independent lifecycle original.
        legacy = read_provider_run_usage_in_session(
            session,
            mapped_ref=mapped_ref,
            as_of=at,
            require_native_census=_requires_native_census(old_saved_runtime),
        )
        legacy_bytes = legacy.model_dump_json()
        assert legacy.coverage_status == "complete" and legacy.total_tokens == 10
        verify_provider_usage_census_in_session(
            session,
            legacy,
            require_native_census=_requires_native_census(old_saved_runtime),
        )
        assert legacy.model_dump_json() == legacy_bytes and native.total_changes == before
        with pytest.raises(ValueError, match="frozen_computation_changed"):
            verify_provider_usage_census_in_session(session, legacy)
