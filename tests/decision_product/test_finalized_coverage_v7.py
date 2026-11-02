"""Synthetic v7 consumer boundaries; not specialist-delivery or qualification proof."""

import json
from copy import deepcopy

import pytest

from packages.kernel.decision_hub_kernel.ports.runtime import AgentExecutionError
from tests.decision_product.finalized_coverage_support import (
    EVIDENCE_ID,
    FACT_ID,
    make_case,
    mapped,
    sha,
)


def versioned_case(version="v7", *, event_plan=False):
    case = make_case(event_plan=event_plan)
    case.update_snapshot(
        schema_version="decision-hub-protected-context." + version,
        specialist_frozen_originals=[],
        specialist_completed_outputs=[],
    )
    return case


@pytest.mark.parametrize("version", ["v5", "v6", "v7"])
@pytest.mark.parametrize("event_plan", [False, True], ids=["synthesis-v2", "synthesis-v3"])
def test_child_coverage_accepts_each_explicit_wire_version_without_mutating_originals(
    version, event_plan,
):
    # Removing v7 recognition must lose valid child evidence, not silently fall back.
    case = versioned_case(version, event_plan=event_plan)
    expected = deepcopy(case.delivery)
    before = case.payload().events_json
    result = mapped(case).result
    assert [row.evidence_id for row in result.evidence_candidates] == [EVIDENCE_ID]
    assert [row.fact_id for row in result.facts] == [FACT_ID]
    assert result.facts[0].value == "42.5"
    assert result.facts[0].attributes == expected["facts"][0]["attributes"]
    assert result.total_tool_calls == 3
    assert case.payload().events_json == before


@pytest.mark.parametrize("version", ["v4", "v8", "unknown"])
def test_unrecognized_snapshot_wire_cannot_authorize_finalized_child_coverage(version):
    with pytest.raises(AgentExecutionError):
        mapped(versioned_case(version))


@pytest.mark.parametrize("key,bad", [
    ("run_id", "other-run"),
    ("request_hash", "0" * 64),
    ("root_session_id", "other-root"),
    ("generation", 2),
    ("command_request_id", "other-command"),
    ("request_id", "other-request"),
    ("snapshot_id", "other-snapshot"),
])
def test_v7_scope_tamper_is_rejected_even_after_its_text_hash_is_recomputed(key, bad):
    case = versioned_case()
    case.update_snapshot(**{key: bad})
    with pytest.raises(AgentExecutionError):
        mapped(case)


@pytest.mark.parametrize("attack", [
    "source-plugin", "duplicate-message", "body-bytes", "reference-hash",
    "prefix-hash", "prefix-tail", "duplicate-prefix",
])
def test_v7_source_hash_and_prefix_guards_remain_effective(attack):
    case = versioned_case()
    if attack == "source-plugin":
        case.snapshot["data"]["source"]["plugin"] = "another-plugin"
    elif attack == "duplicate-message":
        case.events.insert(5, deepcopy(case.snapshot))
    elif attack == "body-bytes":
        case.snapshot["data"]["content"][1]["text"] += " "
    elif attack == "reference-hash":
        case.delivery["source_snapshot"]["body_sha256"] = "0" * 64
    elif attack == "prefix-hash":
        case.delivery["child_prefixes"][0]["eventsHash"] = "0" * 64
    elif attack == "prefix-tail":
        case.delivery["child_prefixes"][0]["lastSeq"] += 1
    else:
        case.delivery["child_prefixes"].append(deepcopy(case.delivery["child_prefixes"][0]))
        case.update_snapshot(declared_prefixes=True)
    with pytest.raises(AgentExecutionError):
        mapped(case)


def test_v7_new_payload_bytes_are_bound_by_the_existing_source_snapshot_hash():
    case = versioned_case()
    body = json.loads(case.snapshot["data"]["content"][1]["text"])
    body["specialist_completed_outputs"] = [{"text": "unattested changed output"}]
    case.snapshot["data"]["content"][1]["text"] = json.dumps(body)
    with pytest.raises(AgentExecutionError):
        mapped(case)


def test_v7_duplicate_json_key_is_rejected_even_with_matching_raw_text_hash():
    case = versioned_case()
    text = case.snapshot["data"]["content"][1]["text"]
    text = text[:-1] + ',"schema_version":"decision-hub-protected-context.v7"}'
    case.snapshot["data"]["content"][1]["text"] = text
    case.delivery["source_snapshot"]["body_sha256"] = sha(text)
    with pytest.raises(AgentExecutionError):
        mapped(case)
