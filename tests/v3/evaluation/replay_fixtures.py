"""明确合成的旧关联传输记录，不代表真实原生来源。"""

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import cast

from packages.core_v3.evaluation.replay_models import (
    BindingOriginal,
    LegacyErrorStep,
    LegacyRecording,
    OriginalRef,
)
from packages.core_v3.evaluation.replay_store import file_ref
from packages.core_v3.research.state_machine import JsonValue

Mutation = Callable[[str, dict[str, JsonValue]], None]
RUN = "synthetic-run"
LINK_HASH = "b" * 64
BUNDLE_HASH = "e" * 64


def put(root: Path, name: str, value: JsonValue) -> OriginalRef:
    path = root / name
    path.write_text(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return file_ref(root, path)


def digest(value: JsonValue) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def _binding(
    root: Path, role: str, payload: dict[str, JsonValue], mutate: Mutation | None
) -> BindingOriginal:
    schema = cast(str, payload["schema_version"])
    if mutate is not None:
        mutate(role, payload)
    return BindingOriginal(
        role=role,
        output_id=role,
        schema_version=schema,
        original=put(root, role.replace(":", "-") + ".json", payload),
    )


def _upstream(root: Path, mutate: Mutation | None) -> tuple[tuple[BindingOriginal, ...], str]:
    definition: dict[str, JsonValue] = {
        "schema_version": "research-pack-definition.v2",
        "policy": "synthetic policy",
    }
    pack_hash = digest(definition)
    task: dict[str, JsonValue] = {
        "schema_version": "research-session-request.v1",
        "run_id": RUN,
        "request_id": "synthetic-logical-request",
        "event_id": "synthetic-event",
        "trigger_snapshot_id": "synthetic-snapshot",
        "instruction": "synthetic task",
    }
    task_hash = digest(task)
    compiled: dict[str, JsonValue] = {
        "schema_version": "research-compiled-policy.v1",
        "rule": "synthetic rule",
    }
    compiled["compiled_hash"] = digest(compiled)
    payloads: dict[str, dict[str, JsonValue]] = {
        "research_request_pack": {
            "schema_version": "research-request-pack.v2",
            "run_id": RUN,
            "definition": definition,
            "definition_hash": pack_hash,
        },
        "research_compiled_policy": {
            "schema_version": "research-compiled-policy-receipt.v1",
            "run_id": RUN,
            "event_id": "synthetic-event",
            "compiled": compiled,
            "pack_definition_hash": pack_hash,
            "full_task_hash": task_hash,
        },
        "research_task_request": {
            "schema_version": "research-task-request.v2",
            "run_id": RUN,
            "request": task,
            "request_hash": task_hash,
            "request_hash_kind": "complete_task_request.v1",
            "pack_definition_hash": pack_hash,
            "compiled_policy_hash": compiled["compiled_hash"],
        },
    }
    return tuple(_binding(root, role, body, mutate) for role, body in payloads.items()), task_hash


def _method(
    root: Path, rows: tuple[BindingOriginal, ...], mutate: Mutation | None
) -> tuple[BindingOriginal, str]:
    bundle: dict[str, JsonValue] = {
        "schema_version": "research-prepared-bundle-identity.v1",
        "run_id": RUN,
        "bundle_hash_kind": "canonical_bundle_rows.v1",
        "bundle_hash": BUNDLE_HASH,
    }
    roles = {
        "research_request_pack": "pack",
        "research_task_request": "task",
        "research_compiled_policy": "compiled",
    }
    for row in rows:
        bundle[roles[row.role]] = {
            "run_id": RUN,
            "role": row.role,
            "output_id": row.output_id,
            "payload_hash": row.original.sha256,
            "row_schema_version": row.schema_version,
        }
    definition: dict[str, JsonValue] = {
        "schema_version": "research-execution-method.v3",
        "bundle": bundle,
        "runtime_id": "synthetic-runtime",
    }
    method_hash = digest(definition)
    payload: dict[str, JsonValue] = {
        "schema_version": "research-execution-method.v3",
        "run_id": RUN,
        "definition": definition,
        "method_hash": method_hash,
        "request_hash": LINK_HASH,
        "request_hash_kind": "dsh_link_identity.v1",
    }
    binding = _binding(root, "research_execution_method", payload, mutate)
    return binding, cast(str, payload["method_hash"])


def _request(
    root: Path, task_hash: str, method_hash: str, mutate: Mutation | None
) -> tuple[dict[str, JsonValue], BindingOriginal]:
    inner: dict[str, JsonValue] = {
        "schema_version": "research-session-request.v1",
        "run_id": RUN,
        "request_id": "synthetic-logical-request",
        "event_id": "synthetic-event",
        "trigger_snapshot_id": "synthetic-snapshot",
        "instruction": "synthetic execution",
    }
    full_hash = digest(inner)
    request: dict[str, JsonValue] = {
        "run_id": RUN,
        "dsh_session_id": "synthetic-session",
        "generation": 1,
        "request_id": "synthetic-native-request",
        "schema_version": "dsh-execution-request.v3",
        "request_hash": full_hash,
        "link_request_hash": LINK_HASH,
        "task_request_hash": task_hash,
        "method_hash": method_hash,
        "bundle_hash": BUNDLE_HASH,
        "execution_request_hash": LINK_HASH,
        "first_execution_request_full_hash": full_hash,
        "request_hash_kind": "canonical_research_session_request.v1",
        "first_execution_request_full_hash_kind": "canonical_research_session_request.v1",
        "task_request_hash_kind": "canonical_research_session_request.v1",
        "link_request_hash_kind": "dsh_link_identity.v1",
        "execution_request_hash_kind": "dsh_link_identity.v1",
        "request": inner,
    }
    return request, _binding(root, "dsh_execution_request:1", request, mutate)


def _integrity(
    root: Path, req: OriginalRef, method_hash: str, prompt_hash: str, mutate: Mutation | None
) -> BindingOriginal:
    return _binding(
        root,
        "dsh_prompt_integrity:1",
        {
            "schema_version": "dsh-prompt-integrity.v2",
            "run_id": RUN,
            "dsh_session_id": "synthetic-session",
            "generation": 1,
            "request_id": "synthetic-native-request",
            "request_hash": LINK_HASH,
            "request_hash_kind": "dsh_link_identity.v1",
            "method_hash": method_hash,
            "bundle_hash": BUNDLE_HASH,
            "prompt_hash": prompt_hash,
            "execution_request_receipt_hash": req.sha256,
        },
        mutate,
    )


def _context(
    request: dict[str, JsonValue], bindings: tuple[BindingOriginal, ...], prompt_hash: str
) -> dict[str, JsonValue]:
    return {
        "run_id": RUN,
        "dsh_session_id": "synthetic-session",
        "generation": 1,
        "request_id": "synthetic-logical-request",
        "event_id": "synthetic-event",
        "snapshot_id": "synthetic-snapshot",
        "execution_request_hash": request["request_hash"],
        "first_linked_request_hash": LINK_HASH,
        "original_task_request_hash": request["task_request_hash"],
        "method_hash": request["method_hash"],
        "bundle_hash": BUNDLE_HASH,
        "prompt_hash": prompt_hash,
        "rows": [
            cast(
                JsonValue,
                {
                    "role": b.role,
                    "output_id": b.output_id,
                    "payload_hash": b.original.sha256,
                    "schema_version": b.schema_version,
                },
            )
            for b in bindings
        ],
    }


def _observations(root: Path, context: dict[str, JsonValue]) -> tuple[OriginalRef, ...]:
    observations: list[OriginalRef] = []
    for index, phase in enumerate(("accepted", "status", "error")):
        reply: JsonValue = (
            None
            if phase == "error"
            else {
                "run_id": RUN,
                "dsh_session_id": "synthetic-session",
                "generation": 1,
                "last_seq": 0,
            }
        )
        observations.append(
            put(
                root,
                f"observation-{index}.json",
                {
                    "schema_version": "research-transport-observation.v1",
                    "trust_level": "request_correlated_unverified",
                    "phase": phase,
                    "context": context,
                    "recorded_at": f"2026-01-01T00:00:0{index}Z",
                    "reply": reply,
                    "error_code": "synthetic_deadline" if phase == "error" else None,
                    "error": {"error_code": "provider_timeout", "cause_code": "synthetic_deadline"}
                    if phase == "error"
                    else None,
                },
            )
        )
    return tuple(observations)


def _owner_refs(root: Path) -> tuple[OriginalRef, OriginalRef, OriginalRef]:
    run = put(
        root,
        "run.json",
        {
            "run_id": RUN,
            "status": "failed",
            "error_code": "provider_timeout",
            "event_id": "synthetic-event",
            "snapshot_id": "synthetic-snapshot",
            "finished_at": "2026-01-01 00:00:03",
        },
    )
    link = put(
        root,
        "link.json",
        {
            "run_id": RUN,
            "dsh_session_id": "synthetic-session",
            "generation": 1,
            "request_hash": LINK_HASH,
            "state": "failed",
            "error_code": "provider_timeout",
            "result_ref": None,
            "result_hash": None,
        },
    )
    prompts = put(
        root,
        "prompts.json",
        [
            {
                "run_id": RUN,
                "dsh_session_id": "synthetic-session",
                "generation": 1,
                "request_id": "synthetic-native-request",
                "request_hash": LINK_HASH,
                "prompt": "synthetic prompt",
            }
        ],
    )
    return run, link, prompts


def legacy_recording(root: Path, *, mutate: Mutation | None = None) -> LegacyRecording:
    rows, task_hash = _upstream(root, mutate)
    method, method_hash = _method(root, rows, mutate)
    request, req = _request(root, task_hash, method_hash, mutate)
    prompt_hash = hashlib.sha256(b"synthetic prompt").hexdigest()
    integrity = _integrity(root, req.original, method_hash, prompt_hash, mutate)
    bindings = (req, *rows, method, integrity)
    context = _context(request, bindings, prompt_hash)
    run, link, prompts = _owner_refs(root)
    return LegacyRecording(
        adapter="legacy_correlated",
        run=run,
        link=link,
        request=req.original,
        observations=_observations(root, context),
        bindings=bindings,
        prompts=prompts,
        expected_errors=(
            LegacyErrorStep(
                sequence=2, transport_code="synthetic_deadline", business_error="provider_timeout"
            ),
        ),
    )
