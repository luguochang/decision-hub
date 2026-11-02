"""Pure V3 selector producer contracts; no model, DB, HTTP or delivery claim."""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import timedelta
from typing import Any

import pytest

from packages.runtime_adapters.dsh_runtime.perpetual_specialist_selectors import (
    specialist_delegation_v3,
)
from packages.runtime_adapters.dsh_runtime.perpetual_specialists import specialist_delegation
from tests.runtime.specialist_v3_fixtures import (
    canonical,
    make_request,
    make_v3_materials,
    refresh_body,
)


def plan(request: Any, materials: dict[str, Any]) -> dict[str, Any]:
    text = specialist_delegation_v3(request, materials)
    return json.loads(text.split("MACRO_POSITIONING_DELEGATION=", 1)[1])


def test_v3_only_changes_plan_version_and_adds_selectors_to_legacy_plan() -> None:
    request = make_request()
    materials = make_v3_materials(request)
    old = json.loads(specialist_delegation(request, materials).split(
        "MACRO_POSITIONING_DELEGATION=", 1)[1])
    new = plan(request, materials)
    assert old["schema_version"] == "native-macro-positioning-delegation.v2"
    assert new.pop("schema_version") == "native-macro-positioning-delegation.v3"
    assert set(new.pop("selectors")) == {"first_pass", "peer_review"}
    old.pop("schema_version")
    assert new == old


@pytest.mark.parametrize("stage", ["first_pass", "peer_review"])
def test_selectors_are_exact_canonical_identity_with_own_original_ref(stage: str) -> None:
    request = make_request()
    materials = make_v3_materials(request)
    catalog = materials["review_originals"]
    selectors = plan(request, materials)["selectors"][stage]
    assert [row["role"] for row in selectors] == ["macro_liquidity", "positioning"]
    for row, original in zip(selectors, catalog["originals"], strict=True):
        value = json.loads(row["selector"])
        assert row["selector"] == canonical(value)
        assert set(value) == {
            "schema_version", "stage", "role", "run_id", "request_hash", "material_ref"}
        assert value == {
            "schema_version": "decision-hub-specialist-selector.v1", "stage": stage,
            "role": row["role"], "run_id": request.run_id,
            "request_hash": catalog["request_hash"], "material_ref": original["source_ref"],
        }


def test_request_budget_ownership_and_catalog_values_are_not_mutated() -> None:
    request = make_request()
    materials = make_v3_materials(request)
    before = request.model_dump(mode="json"), deepcopy(materials)
    result = plan(request, materials)
    assert (request.model_dump(mode="json"), materials) == before
    assert result["root_owned_requirement_ids"] == [
        "macro_transmission", "cross_asset_confirmation", "usd_reserve_balances"]
    assert result["budget"] == before[0]["execution_budget"]
    assert result["peer_input_policy"]["forbidden_without_ids"] is True
    assert result["cross_review"]["reuse_first_pass_sessions"] is True
    assert result["cross_review"]["before_synthesis"] is True


def test_catalog_presence_cannot_fall_back_when_top_level_groups_are_absent() -> None:
    request = make_request()
    materials = make_v3_materials(request)
    del materials["macro_liquidity_context"], materials["positioning_conditional"]
    assert plan(request, materials)["schema_version"] == "native-macro-positioning-delegation.v3"


def test_scientifically_unavailable_groups_are_still_complete_source_rows() -> None:
    request = make_request()
    materials = make_v3_materials(request, {
        "macro_liquidity_context": {"status": "unavailable"},
        "positioning_conditional": {"status": "not_qualified"},
    })
    assert len(plan(request, materials)["selectors"]["first_pass"]) == 2


@pytest.mark.parametrize("materials", [{}, {"unrelated": {}}, {"base_probabilities": None}])
def test_no_optional_group_keeps_non_specialist_context_empty(materials: dict[str, Any]) -> None:
    assert specialist_delegation_v3(make_request(), materials) == ""


def damage(materials: dict[str, Any], case: str, request: Any) -> None:
    catalog = materials["review_originals"]
    first, second = catalog["originals"]
    if case == "missing_catalog":
        del materials["review_originals"]
    elif case == "missing_role":
        catalog["originals"].pop()
    elif case == "duplicate_role":
        extra = deepcopy(first)
        extra["source_ref"]["ref"] += ":duplicate"
        catalog["originals"].append(extra)
    elif case == "duplicate_ref":
        second["source_ref"] = deepcopy(first["source_ref"])
    elif case == "wrong_kind":
        first["source_kind"] = "run_evidence"
    elif case == "cross_run":
        catalog["run_id"] = "different-run"
    elif case == "request_hash":
        catalog["request_hash"] = "c" * 64
    elif case == "bad_hash":
        first["source_ref"]["hash"] = "c" * 64
    elif case == "null_parent":
        first["original_ref"] = None
    elif case == "noncanonical":
        first["body_json"] = json.dumps(json.loads(first["body_json"]), indent=2)
    elif case == "wrong_path":
        body = json.loads(first["body_json"])
        body["child_path"] = "/positioning_conditional"
        refresh_body(first, body)
    elif case == "wrong_parent":
        body = json.loads(first["body_json"])
        body["parent_ref"]["hash"] = "c" * 64
        refresh_body(first, body)
    elif case == "wrapper_extra":
        body = json.loads(first["body_json"])
        body["extra"] = "not-authorized"
        refresh_body(first, body)
    elif case == "invalid_timestamp":
        catalog["as_of"] = "not-a-timestamp"
    elif case == "timezone_missing":
        catalog["as_of"] = request.pit_cutoff_at.replace(tzinfo=None).isoformat()
    elif case == "material_limit":
        body = json.loads(first["body_json"])
        body["macro_liquidity_context"] = {"blob": "x" * 256_001}
        refresh_body(first, body)
    elif case == "catalog_limit":
        raw = canonical({"blob": "x" * 640_001})
        catalog["originals"].append({
            "source_ref": {
                "ref": "review-original:overflow",
                "hash": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            },
            "original_ref": None, "source_kind": "run_evidence", "role": "research_evidence",
            "body_json": raw,
        })
    elif case == "catalog_extra":
        catalog["extra"] = "not-part-of-schema"
    else:
        raise AssertionError(case)


@pytest.mark.parametrize("case", [
    "missing_catalog", "missing_role", "duplicate_role", "duplicate_ref", "wrong_kind",
    "cross_run", "request_hash", "bad_hash", "null_parent", "noncanonical", "wrong_path",
    "wrong_parent", "wrapper_extra", "invalid_timestamp", "timezone_missing", "material_limit",
    "catalog_limit", "catalog_extra",
])
def test_invalid_optional_originals_fail_without_legacy_fallback(case: str) -> None:
    request = make_request()
    materials = make_v3_materials(request)
    damage(materials, case, request)
    with pytest.raises(ValueError):
        specialist_delegation_v3(request, materials)


def test_tool_instructions_require_only_selector_and_original_sessions() -> None:
    request = make_request()
    text = specialist_delegation_v3(request, make_v3_materials(request)).split(
        "MACRO_POSITIONING_DELEGATION=", 1)[0]
    assert "description='decision-hub-specialist:'+role" in text
    assert "prompt equal to that row's exact canonical selector string" in text
    assert "message is only the selector, not copied report text" in text
    assert "original actual session" in text
    assert "every started child turn terminal before prepare/finalize" in text
    assert "ROOT independently completes root_owned_requirement_ids" in text
    assert "does not rewrite canonical actor_id or allowed capability routes" in text


def test_non_string_catalog_role_is_rejected_without_bypass() -> None:
    request = make_request()
    materials = make_v3_materials(request)
    materials["review_originals"]["originals"][0]["role"] = []
    with pytest.raises(ValueError):
        specialist_delegation_v3(request, materials)



@pytest.mark.parametrize("seconds_after_pit", [1, 60 * 60 * 24 * 365 * 200])
def test_catalog_construction_timestamp_after_pit_is_not_a_source_time_gate(
    seconds_after_pit: int,
) -> None:
    request = make_request()
    materials = make_v3_materials(request)
    materials["review_originals"]["as_of"] = (
        request.pit_cutoff_at + timedelta(seconds=seconds_after_pit)
    ).isoformat().replace("+00:00", "Z")
    before = deepcopy(materials)
    result = plan(request, materials)
    assert result["schema_version"] == "native-macro-positioning-delegation.v3"
    assert len(result["selectors"]["first_pass"]) == 2
    assert materials == before


@pytest.mark.parametrize("stamp", [None, "2026-13-01T00:00:00Z", "2026-11-01T23:59:60Z"])
def test_invalid_catalog_construction_stamp_is_rejected(stamp: str | None) -> None:
    request = make_request()
    materials = make_v3_materials(request)
    materials["review_originals"]["as_of"] = stamp
    with pytest.raises(ValueError):
        specialist_delegation_v3(request, materials)



@pytest.mark.parametrize("stamp", [
    "2026-11-01 00:00:00Z", "2026-11-01T00:00:00+00:00", "2026-11-01T00:00Z",
    "2026-11-01T00:00:00.1234567Z", "2026-02-29T00:00:00Z",
])
def test_catalog_timestamp_requires_original_canonical_wire_format(stamp: str) -> None:
    request = make_request()
    materials = make_v3_materials(request)
    materials["review_originals"]["as_of"] = stamp
    with pytest.raises(ValueError):
        specialist_delegation_v3(request, materials)
