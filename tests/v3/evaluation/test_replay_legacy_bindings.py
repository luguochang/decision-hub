"""合成内部篡改连同新raw SHA入册，仍不能冒充原语义绑定。"""

from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.evaluation.replay_legacy import replay_legacy
from packages.core_v3.evaluation.replay_models import LegacyErrorStep, OriginalRef
from packages.core_v3.evaluation.replay_store import read_json, read_value
from packages.core_v3.research.state_machine import JsonValue
from tests.v3.evaluation.replay_fixtures import digest, legacy_recording, put

ROLES = (
    "research_request_pack",
    "research_task_request",
    "research_compiled_policy",
    "research_execution_method",
    "dsh_execution_request:1",
    "dsh_prompt_integrity:1",
)


@pytest.mark.parametrize(
    "role,nested",
    [
        ("research_request_pack", "definition"),
        ("research_task_request", "request"),
        ("research_compiled_policy", "compiled"),
        ("research_execution_method", "definition"),
    ],
)
def test_repacked_inner_body_still_requires_its_original_semantic_hash(
    tmp_path: Path, role: str, nested: str
) -> None:
    def mutate(current: str, payload: dict[str, JsonValue]) -> None:
        if current == role:
            body = payload[nested]
            assert isinstance(body, dict)
            body["tampered_synthetic_instruction"] = "changed after semantic hash was computed"

    spec = legacy_recording(tmp_path, mutate=mutate)
    # 所有raw SHA/长度与六行元数据都是篡改后新值，不靠旧raw SHA拦截。
    for binding in spec.bindings:
        read_json(tmp_path, binding.original)
    with pytest.raises(CoreError):
        replay_legacy(tmp_path, spec)


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize(
    "field,value", [("schema_version", "unknown.v99"), ("run_id", "foreign-run")]
)
def test_each_payload_owns_its_schema_and_run_even_when_outer_rows_match(
    tmp_path: Path, role: str, field: str, value: str
) -> None:
    def mutate(current: str, payload: dict[str, JsonValue]) -> None:
        if current == role:
            payload[field] = value

    spec = legacy_recording(tmp_path, mutate=mutate)
    with pytest.raises(CoreError):
        replay_legacy(tmp_path, spec)


@pytest.mark.parametrize(
    "role,field",
    [
        ("dsh_execution_request:1", "request_hash_kind"),
        ("dsh_execution_request:1", "link_request_hash_kind"),
        ("dsh_execution_request:1", "execution_request_hash_kind"),
        ("dsh_execution_request:1", "first_execution_request_full_hash_kind"),
        ("dsh_execution_request:1", "task_request_hash_kind"),
        ("research_task_request", "request_hash_kind"),
        ("research_execution_method", "request_hash_kind"),
        ("dsh_prompt_integrity:1", "request_hash_kind"),
    ],
)
def test_hash_kind_is_not_an_opaque_unchecked_label(tmp_path: Path, role: str, field: str) -> None:
    def mutate(current: str, payload: dict[str, JsonValue]) -> None:
        if current == role:
            payload[field] = "unverified.synthetic.algorithm.v99"

    with pytest.raises(CoreError):
        replay_legacy(tmp_path, legacy_recording(tmp_path, mutate=mutate))


@pytest.mark.parametrize(
    "role,field",
    [
        ("research_request_pack", "definition_hash"),
        ("research_compiled_policy", "full_task_hash"),
        ("research_compiled_policy", "pack_definition_hash"),
        ("research_task_request", "compiled_policy_hash"),
        ("dsh_prompt_integrity:1", "method_hash"),
        ("dsh_prompt_integrity:1", "bundle_hash"),
        ("dsh_execution_request:1", "execution_request_hash"),
        ("dsh_execution_request:1", "first_execution_request_full_hash"),
    ],
)
def test_missing_required_semantic_hash_is_not_an_equal_none_binding(
    tmp_path: Path, role: str, field: str
) -> None:
    def mutate(current: str, payload: dict[str, JsonValue]) -> None:
        if current == role:
            payload.pop(field)

    with pytest.raises(CoreError):
        replay_legacy(tmp_path, legacy_recording(tmp_path, mutate=mutate))


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", "unknown-bundle.v99"),
        ("bundle_hash_kind", "unknown-bundle-hash.v99"),
        ("run_id", "foreign-run"),
    ],
)
def test_declared_bundle_version_kind_and_owner_are_bound(
    tmp_path: Path, field: str, value: str
) -> None:
    def mutate(role: str, payload: dict[str, JsonValue]) -> None:
        if role == "research_execution_method":
            definition = payload["definition"]
            assert isinstance(definition, dict)
            bundle = definition["bundle"]
            assert isinstance(bundle, dict)
            bundle[field] = value

    with pytest.raises(CoreError):
        replay_legacy(tmp_path, legacy_recording(tmp_path, mutate=mutate))


def test_prompt_hash_uses_exact_utf8_without_whitespace_normalization(tmp_path: Path) -> None:
    spec = legacy_recording(tmp_path)
    value = read_value(tmp_path, spec.prompts)
    assert isinstance(value, list) and isinstance(value[0], dict)
    value[0]["prompt"] = "synthetic prompt\n"
    spec = spec.model_copy(update={"prompts": put(tmp_path, spec.prompts.path, value)})
    with pytest.raises(CoreError):
        replay_legacy(tmp_path, spec)


def test_distinct_recorded_error_steps_are_consumed_without_rewriting_the_cause(
    tmp_path: Path,
) -> None:
    spec = legacy_recording(tmp_path)
    previous = read_json(tmp_path, spec.observations[-1])
    previous["error_code"] = "synthetic_conflict"
    previous["error"] = {
        "error_code": "synthetic_binding_missing",
        "cause_code": "synthetic_conflict",
    }
    last = read_json(tmp_path, spec.observations[-1])
    last["recorded_at"] = "2026-01-01T00:00:03Z"
    observations = (
        *spec.observations[:-1],
        put(tmp_path, "intermediate.json", previous),
        put(tmp_path, "final.json", last),
    )
    spec = spec.model_copy(
        update={
            "observations": observations,
            "expected_errors": (
                LegacyErrorStep(
                    sequence=2,
                    transport_code="synthetic_conflict",
                    business_error="synthetic_binding_missing",
                ),
                LegacyErrorStep(
                    sequence=3,
                    transport_code="synthetic_deadline",
                    business_error="provider_timeout",
                ),
            ),
        }
    )
    result = replay_legacy(tmp_path, spec)
    assert result.consumed == 4 and result.code == "synthetic_deadline"
    with pytest.raises(CoreError):
        replay_legacy(
            tmp_path, spec.model_copy(update={"expected_errors": spec.expected_errors[-1:]})
        )


@pytest.mark.parametrize("field", ["request_id", "dsh_session_id"])
def test_mutually_missing_provider_identity_is_not_a_proven_binding(
    tmp_path: Path, field: str
) -> None:
    def mutate(role: str, payload: dict[str, JsonValue]) -> None:
        if role in {"dsh_execution_request:1", "dsh_prompt_integrity:1"}:
            payload.pop(field)

    spec = legacy_recording(tmp_path, mutate=mutate)
    prompts = read_value(tmp_path, spec.prompts)
    assert isinstance(prompts, list) and isinstance(prompts[0], dict)
    prompts[0].pop(field)
    spec = spec.model_copy(update={"prompts": put(tmp_path, spec.prompts.path, prompts)})
    if field == "dsh_session_id":
        link = read_json(tmp_path, spec.link)
        link.pop(field)
        changed: list[OriginalRef] = []
        for ref in spec.observations:
            value = read_json(tmp_path, ref)
            context = value["context"]
            assert isinstance(context, dict)
            context.pop(field)
            reply = value.get("reply")
            if isinstance(reply, dict):
                reply.pop(field)
            changed.append(put(tmp_path, ref.path, value))
        spec = spec.model_copy(
            update={"link": put(tmp_path, spec.link.path, link), "observations": tuple(changed)}
        )
    with pytest.raises(CoreError):
        replay_legacy(tmp_path, spec)


@pytest.mark.parametrize(
    "field,value",
    [
        ("output_id", "foreign-output"),
        ("payload_hash", "f" * 64),
        ("role", "research_request_pack"),
        ("row_schema_version", "unknown.v99"),
        ("run_id", "foreign-run"),
    ],
)
def test_rehashed_method_cannot_rebind_bundle_rows_to_other_sources(
    tmp_path: Path, field: str, value: str
) -> None:
    def mutate(role: str, payload: dict[str, JsonValue]) -> None:
        if role == "research_execution_method":
            definition = payload["definition"]
            assert isinstance(definition, dict)
            bundle = definition["bundle"]
            assert isinstance(bundle, dict) and isinstance(bundle["task"], dict)
            bundle["task"][field] = value
            payload["method_hash"] = digest(definition)

    with pytest.raises(CoreError):
        replay_legacy(tmp_path, legacy_recording(tmp_path, mutate=mutate))
