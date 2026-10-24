"""回放旧关联传输语义；不声称运行旧业务或验证原生Host来源。"""

import hashlib
import json
from datetime import datetime
from pathlib import Path

from packages.core_v3.evaluation.replay_models import LegacyErrorStep, LegacyRecording, Outcome
from packages.core_v3.evaluation.replay_store import problem, read_json, read_value
from packages.core_v3.research.state_machine import JsonValue

Body = dict[str, JsonValue]


def _object(value: JsonValue, reason: str) -> Body:
    if not isinstance(value, dict):
        problem(reason, "corrupt")
    return value


def _text(value: JsonValue, reason: str) -> str:
    if not isinstance(value, str) or not value.strip():
        problem(reason, "corrupt")
    return value


def _required(body: Body, names: str, *, hashes: bool = False) -> None:
    for name in names.split():
        value = _text(body.get(name), "legacy_required_" + name)
        if hashes and (len(value) != 64 or any(c not in "0123456789abcdef" for c in value)):
            problem("legacy_hash_invalid_" + name, "corrupt")


def _same(body: Body, key: str, expected: JsonValue) -> None:
    actual = body.get(key)
    if actual != expected or type(actual) is not type(expected):
        problem("legacy_binding_" + key)


def _version(body: Body, expected: str) -> None:
    if body.get("schema_version") != expected:
        problem("legacy_version_unsupported", "unavailable")


def _canonical(body: JsonValue) -> bytes:
    return json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def _hashed(body: Body, key: str, value: JsonValue) -> None:
    _required(body, key, hashes=True)
    _same(body, key, hashlib.sha256(_canonical(value)).hexdigest())


def _envelope(request: Body) -> None:
    _version(request, "dsh-execution-request.v3")
    _required(request, "run_id dsh_session_id request_id")
    _required(
        request,
        "request_hash link_request_hash task_request_hash method_hash bundle_hash "
        "execution_request_hash first_execution_request_full_hash",
        hashes=True,
    )
    for key in (
        "request_hash_kind",
        "first_execution_request_full_hash_kind",
        "task_request_hash_kind",
    ):
        _same(request, key, "canonical_research_session_request.v1")
    for key in ("link_request_hash_kind", "execution_request_hash_kind"):
        _same(request, key, "dsh_link_identity.v1")
    generation = request.get("generation")
    if type(generation) is not int or generation < 1:
        problem("legacy_generation_invalid", "corrupt")
    inner = _object(request.get("request"), "legacy_request_body_missing")
    _version(inner, "research-session-request.v1")
    _required(inner, "run_id request_id event_id trigger_snapshot_id")
    _same(inner, "run_id", request["run_id"])
    _hashed(request, "request_hash", inner)
    _same(request, "first_execution_request_full_hash", request["request_hash"])
    _same(request, "execution_request_hash", request["link_request_hash"])


def _request_context(root: Path, spec: LegacyRecording) -> tuple[Body, Body]:
    run, link, request = (read_json(root, ref) for ref in (spec.run, spec.link, spec.request))
    _envelope(request)
    _required(run, "run_id event_id snapshot_id finished_at error_code")
    _required(link, "run_id dsh_session_id")
    _required(link, "request_hash", hashes=True)
    if run.get("status") != "failed":
        problem("legacy_run_not_terminal_failed")
    if (
        _text(link.get("state"), "legacy_link_state_invalid") not in {"idle", "running", "failed"}
        or "result_ref" not in link
        or "result_hash" not in link
        or link["result_ref"] is not None
        or link["result_hash"] is not None
    ):
        problem("legacy_result_or_nonfailure_link")
    for key in ("run_id", "dsh_session_id", "generation"):
        _same(link, key, request[key])
    _same(run, "run_id", request["run_id"])
    _same(link, "request_hash", request["link_request_hash"])
    inner = _object(request["request"], "legacy_request_body_missing")
    _same(inner, "event_id", run["event_id"])
    _same(inner, "trigger_snapshot_id", run["snapshot_id"])
    return run, request


def _verify_prompt(root: Path, spec: LegacyRecording, request: Body, context: Body) -> None:
    prompts = read_value(root, spec.prompts)
    if not isinstance(prompts, list):
        problem("legacy_prompts_invalid", "corrupt")
    matches = [
        item
        for item in prompts
        if isinstance(item, dict) and item.get("generation") == request["generation"]
    ]
    if len(matches) != 1:
        problem("legacy_prompt_generation_missing", "unavailable")
    prompt = matches[0]
    for key in ("run_id", "dsh_session_id", "generation", "request_id"):
        _same(prompt, key, request[key])
    _same(prompt, "request_hash", request["link_request_hash"])
    original = _text(prompt.get("prompt"), "legacy_prompt_missing")
    _same(context, "prompt_hash", hashlib.sha256(original.encode()).hexdigest())


def _binding_bodies(
    root: Path, spec: LegacyRecording, request: Body, context: Body
) -> dict[str, Body]:
    generation = request["generation"]
    versions = {
        "research_request_pack": "research-request-pack.v2",
        "research_task_request": "research-task-request.v2",
        "research_compiled_policy": "research-compiled-policy-receipt.v1",
        "research_execution_method": "research-execution-method.v3",
        f"dsh_execution_request:{generation}": "dsh-execution-request.v3",
        f"dsh_prompt_integrity:{generation}": "dsh-prompt-integrity.v2",
    }
    by_role = {item.role: item for item in spec.bindings}
    rows = context.get("rows")
    if (
        set(by_role) != set(versions)
        or len(spec.bindings) != len(versions)
        or not isinstance(rows, list)
        or len(rows) != len(versions)
    ):
        problem("legacy_binding_coverage_missing", "unavailable")
    bodies: dict[str, Body] = {}
    for value in rows:
        row = _object(value, "legacy_row_invalid")
        role = _text(row.get("role"), "legacy_role_missing")
        if role not in by_role or role in bodies:
            problem("legacy_binding_role_mismatch")
        binding = by_role[role]
        _text(binding.output_id, "legacy_output_id_missing")
        for key, expected in (
            ("output_id", binding.output_id),
            ("payload_hash", binding.original.sha256),
            ("schema_version", versions[role]),
        ):
            _same(row, key, expected)
        if binding.schema_version != versions[role]:
            problem("legacy_row_schema_unsupported", "unavailable")
        payload = read_json(root, binding.original)
        _version(payload, versions[role])
        _same(payload, "run_id", request["run_id"])
        if role.startswith("dsh_execution_request:") and binding.original != spec.request:
            problem("legacy_request_row_mismatch")
        bodies[role] = payload
    return bodies


def _bundle(definition: Body, spec: LegacyRecording, request: Body) -> None:
    bundle = _object(definition.get("bundle"), "legacy_bundle_missing")
    _version(bundle, "research-prepared-bundle-identity.v1")
    _same(bundle, "run_id", request["run_id"])
    _same(bundle, "bundle_hash_kind", "canonical_bundle_rows.v1")
    _same(bundle, "bundle_hash", request["bundle_hash"])
    by_role = {item.role: item for item in spec.bindings}
    for key, role in (
        ("pack", "research_request_pack"),
        ("task", "research_task_request"),
        ("compiled", "research_compiled_policy"),
    ):
        row, binding = _object(bundle.get(key), "legacy_bundle_row_missing"), by_role[role]
        for field, value in (
            ("run_id", request["run_id"]),
            ("role", role),
            ("output_id", binding.output_id),
            ("payload_hash", binding.original.sha256),
            ("row_schema_version", binding.schema_version),
        ):
            _same(row, field, value)


def _verify_bindings(root: Path, spec: LegacyRecording, request: Body, context: Body) -> None:
    bodies = _binding_bodies(root, spec, request, context)
    pack, task = bodies["research_request_pack"], bodies["research_task_request"]
    receipt, method = bodies["research_compiled_policy"], bodies["research_execution_method"]
    definition = _object(pack.get("definition"), "legacy_pack_definition_missing")
    _version(definition, "research-pack-definition.v2")
    _hashed(pack, "definition_hash", definition)
    _same(task, "pack_definition_hash", pack["definition_hash"])
    _same(receipt, "pack_definition_hash", pack["definition_hash"])
    inner = _object(task.get("request"), "legacy_task_request_missing")
    _version(inner, "research-session-request.v1")
    execution_inner = _object(request["request"], "legacy_request_body_missing")
    for key in ("run_id", "request_id", "event_id", "trigger_snapshot_id"):
        _same(inner, key, execution_inner[key])
    _same(task, "request_hash_kind", "complete_task_request.v1")
    _hashed(task, "request_hash", inner)
    _same(task, "request_hash", request["task_request_hash"])
    _same(receipt, "full_task_hash", task["request_hash"])
    _same(receipt, "event_id", inner["event_id"])
    compiled = _object(receipt.get("compiled"), "legacy_compiled_missing")
    _version(compiled, "research-compiled-policy.v1")
    _hashed(compiled, "compiled_hash", {k: v for k, v in compiled.items() if k != "compiled_hash"})
    _same(task, "compiled_policy_hash", compiled["compiled_hash"])
    definition = _object(method.get("definition"), "legacy_method_definition_missing")
    _version(definition, "research-execution-method.v3")
    _hashed(method, "method_hash", definition)
    _same(method, "method_hash", request["method_hash"])
    _same(method, "request_hash", request["link_request_hash"])
    _same(method, "request_hash_kind", "dsh_link_identity.v1")
    _bundle(definition, spec, request)
    integrity = bodies[f"dsh_prompt_integrity:{request['generation']}"]
    for key in ("dsh_session_id", "generation", "request_id", "method_hash", "bundle_hash"):
        _same(integrity, key, request[key])
    _same(integrity, "request_hash_kind", "dsh_link_identity.v1")
    _same(integrity, "request_hash", request["link_request_hash"])
    _same(integrity, "execution_request_receipt_hash", spec.request.sha256)
    _same(integrity, "prompt_hash", context["prompt_hash"])


def _verify_context(run: Body, request: Body, context: Body) -> None:
    _required(context, "prompt_hash", hashes=True)
    for key in ("run_id", "dsh_session_id", "generation", "method_hash", "bundle_hash"):
        _same(context, key, request[key])
    for key in ("event_id", "snapshot_id"):
        _same(context, key, run[key])
    inner = _object(request["request"], "legacy_request_body_missing")
    _same(context, "request_id", inner["request_id"])
    for key, field in (
        ("execution_request_hash", "request_hash"),
        ("first_linked_request_hash", "link_request_hash"),
        ("original_task_request_hash", "task_request_hash"),
    ):
        _same(context, key, request[field])


def _instant(value: JsonValue) -> datetime:
    try:
        instant = datetime.fromisoformat(_text(value, "legacy_time_missing"))
        if instant.utcoffset() is None:
            raise ValueError("原始观察时间未注明时区。")
        return instant
    except ValueError:
        problem("legacy_observation_time_invalid", "corrupt")


def _observe(value: dict[str, JsonValue], request: dict[str, JsonValue], previous: str) -> str:
    phase = _text(value.get("phase"), "legacy_phase_missing")
    allowed = {
        "": {"accepted"},
        "accepted": {"status"},
        "status": {"status", "error"},
        "error": {"error"},
    }
    if phase not in allowed[previous]:
        problem("legacy_phase_order_unsupported", "unavailable")
    if phase != "error":
        if value.get("error") is not None or value.get("error_code") is not None:
            problem("legacy_reply_contains_error")
        reply = _object(value.get("reply"), "legacy_reply_missing")
        for key in ("run_id", "dsh_session_id", "generation"):
            _same(reply, key, request.get(key))
    elif value.get("reply") is not None:
        problem("legacy_error_has_reply")
    return phase


def replay_legacy(root: Path, spec: LegacyRecording) -> Outcome:
    run, request = _request_context(root, spec)
    originals = [read_json(root, ref) for ref in spec.observations]
    context = _object(originals[0].get("context"), "legacy_context_missing")
    _verify_context(run, request, context)
    _verify_bindings(root, spec, request, context)
    _verify_prompt(root, spec, request, context)
    phase, previous_time = "", None
    cause, business, last_sequence = None, None, -1
    errors: list[LegacyErrorStep] = []
    for index, value in enumerate(originals):
        if (
            value.get("schema_version") != "research-transport-observation.v1"
            or value.get("trust_level") != spec.trust_level
        ):
            problem("legacy_observation_version_or_trust_changed", "unavailable")
        if _canonical(value.get("context")) != _canonical(context):
            problem("legacy_observation_context_changed")
        instant = _instant(value.get("recorded_at"))
        if previous_time is not None and instant < previous_time:
            problem("legacy_observation_time_reversed")
        previous_time, phase = instant, _observe(value, request, phase)
        if phase == "status":
            reply = _object(value.get("reply"), "legacy_status_missing")
            seq = reply.get("last_seq")
            if type(seq) is not int or seq < last_sequence:
                problem("legacy_status_sequence_invalid")
            last_sequence = seq
        if phase == "error":
            error = _object(value.get("error"), "legacy_error_missing")
            new_cause = _text(value.get("error_code"), "legacy_cause_missing")
            new_business = _text(error.get("error_code"), "legacy_business_error_missing")
            _same(error, "cause_code", new_cause)
            errors.append(
                LegacyErrorStep(
                    sequence=index, transport_code=new_cause, business_error=new_business
                )
            )
            cause, business = new_cause, new_business
    if phase != "error" or cause is None or business is None:
        problem("legacy_terminal_error_missing", "unavailable")
    _same(run, "error_code", business)
    if tuple(errors) != spec.expected_errors:
        problem("legacy_registered_error_vector_mismatch")
    return Outcome(
        kind="error",
        namespace="legacy_transport",
        code=cause,
        business_error=business,
        consumed=len(originals),
    )
