"""One private original chain covering the official pre-RPC control projection."""

from __future__ import annotations

import copy
import json

import pytest

from packages.contracts_py.decision_hub_contracts import DshSessionCompletion
from packages.kernel.decision_hub_kernel.application.dsh_sessions import DshSessionLinkService
from packages.kernel.decision_hub_kernel.application.native_conversation_census import (
    NativeConversationCensusService,
)
from packages.kernel.decision_hub_kernel.application.provider_input_receipts import (
    ProviderInputReceiptService,
    sha,
    tool_arguments_json,
)
from packages.kernel.decision_hub_kernel.application.research_provider_usage import (
    _root_projection_matches,
    read_provider_run_usage_in_session,
    verify_provider_usage_census_in_session,
)
from packages.kernel.decision_hub_kernel.application.research_publication_binding import (
    native_observation_context_in_session,
    observation_sha,
    read_mapped_observation,
    read_transport_observation,
    store_mapped_observation,
    store_transport_observation,
)
from packages.kernel.decision_hub_kernel.persistence.db import DshSessionPromptRecord, utcnow
from tests.dsh_native.test_native_conversation_census import census, rehash
from tests.dsh_native.test_native_conversation_census import usage_active as usage_fixture
from tests.dsh_native.test_provider_input_receipts import _mapped, finish
from tests.orchestration.test_agentic_research_graph import _causal_case, _horizons
from tests.research.test_full_method_v2_bundle import (
    forbid_external_connections as forbid_external_connections,
)

pytestmark = pytest.mark.usefixtures("forbid_external_connections")


@pytest.fixture
def usage_active(tmp_path, request):
    yield from usage_fixture.__wrapped__(tmp_path, request)


def test_authenticated_full_census_with_exact_rpc_tail_and_missing_body_rejected(usage_active):
    from packages.contracts_py.decision_hub_contracts import ResearchSynthesisCandidate

    prepared, payload = usage_active
    provider = ProviderInputReceiptService(prepared.database)
    recorded = provider.record_input(payload)
    provider.record_finish(finish(payload, recorded))
    value = census(payload).model_dump(mode="json")
    complete = json.loads(value["sessions"][0]["events_json"])
    for item, seq in zip(complete, (0, 1, 5, 6), strict=True):
        item["payload"]["event"]["seq"] = seq
        item["payload"]["event"]["time"] = 1_000 + seq
    encoded = tool_arguments_json(complete)
    value["sessions"][0].update(
        events_json=encoded, events_sha256=sha(encoded), native_last_seq=6, terminal_seq=6
    )
    saved = NativeConversationCensusService(prepared.database).record(rehash(value))
    candidate = ResearchSynthesisCandidate.model_validate(
        dict(
            schema_version="research-synthesis-candidate.v1",
            request_id=prepared.request.request_id,
            causal_case=_causal_case(
                thesis="Controlled official RPC cut.", unresolved_questions=[]
            ),
            horizons=_horizons(),
        )
    )
    seed = _mapped(prepared, candidate, {"candidate": candidate.model_dump(mode="json")})
    with prepared.database.session() as session:
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        mapping = read_mapped_observation(session, seed)
        transport = read_transport_observation(session, mapping.mapping_input_ref)
        prompt = session.get(DshSessionPromptRecord, (payload.run_id, payload.generation))
        anchor = {
            "method": "session.event",
            "payload": {
                "sessionId": payload.root_session_id,
                "event": {
                    "type": "user/message", "seq": 2, "time": 1_002,
                    "data": {
                        "id": "controlled-actual-rpc",
                        "source": {"kind": "user", "rpcId": prompt.request_id},
                        "content": [{"type": "text", "text": prompt.prompt}],
                    },
                },
            },
        }
        call, result = json.loads(transport.reply.events_json)
        call["payload"]["event"]["seq"] = 3
        result["payload"]["event"]["seq"] = 4
        # Actual Host resultEvents includes the RPC and whole tail. Its native
        # history/hash is not extended with the independently retained prefix.
        events = [anchor, call, result, *complete[2:]]
        body = tool_arguments_json(events)
        now = utcnow()
        reply = transport.reply.model_copy(update={
            "events_json": body, "result_hash": sha("\0" + body), "last_seq": 6,
            "started_at": now, "finished_at": now,
        })
        original = store_transport_observation(session, transport.model_copy(update={
            "reply": reply, "events_json_hash": sha(body), "recorded_at": now,
        }))
        selection = mapping.selection.model_copy(update={
            "call_event_index": 1, "result_event_index": 2,
            "call_event_hash": observation_sha(call), "result_event_hash": observation_sha(result),
            "call_seq": 3, "result_seq": 4,
        })
        mapped_ref = store_mapped_observation(
            session,
            mapping.model_copy(update={
                "mapping_input_ref": original, "latest_transport_ref": original,
                "selection": selection, "recorded_at": now,
            }),
            binding_validator=lambda selected: native_observation_context_in_session(
                selected, prepared.request.run_id
            ),
        )
    DshSessionLinkService(prepared.database).complete(
        DshSessionCompletion(
            schema_version="dsh-session-completion.v1", run_id=payload.run_id,
            dsh_session_id=payload.root_session_id, generation=1, terminal_status="completed",
            last_seq=reply.last_seq, trace_ref=reply.trace_ref,
            result_ref=f"hub://runs/{payload.run_id}/result", result_hash=reply.result_hash,
            completed_at=reply.finished_at, error=None,
        ), authenticated_host=True,
    )
    with prepared.database.session() as session:
        session.connection().exec_driver_sql("BEGIN")
        native = session.connection().connection.driver_connection
        before = native.total_changes
        mapped = read_mapped_observation(session, mapped_ref)
        context = mapped.context
        usage = read_provider_run_usage_in_session(session, mapped_ref=mapped_ref, as_of=utcnow())
        assert usage.coverage_status == "complete" and usage.expected_dispatches == 1
        assert usage.total_tokens == 10 and usage.cost_usd is None
        assert saved.reference in usage.source_refs
        verify_provider_usage_census_in_session(session, usage)
        assert _root_projection_matches(session, context, reply, complete)
        for mutation in (
            "missing_tail", "duplicate_tail", "changed_tail", "missing_rpc", "duplicate_rpc",
            "other_rpc", "changed_prompt", "ids_only", "different_session",
        ):
            altered = copy.deepcopy(events)
            if mutation == "missing_tail":
                altered.pop(-2)
            elif mutation == "duplicate_tail":
                altered.append(copy.deepcopy(altered[-1]))
            elif mutation == "changed_tail":
                altered[-1]["payload"]["event"]["time"] += 1
            elif mutation == "missing_rpc":
                altered.pop(0)
            elif mutation == "duplicate_rpc":
                altered.insert(1, copy.deepcopy(altered[0]))
            elif mutation == "other_rpc":
                altered[0]["payload"]["event"]["data"]["source"]["rpcId"] = "other-rpc"
            elif mutation in {"changed_prompt", "ids_only"}:
                altered[0]["payload"]["event"]["data"]["content"][0]["text"] = mutation
            else:
                altered[0]["payload"]["sessionId"] = "other-root"
            changed = reply.model_copy(update={"events_json": tool_arguments_json(altered)})
            assert not _root_projection_matches(session, context, changed, complete), mutation
        # Lack of authentic full controls cannot be repaired by the raw tail.
        assert not _root_projection_matches(session, context, reply, complete[:-1])
        assert native.total_changes == before
