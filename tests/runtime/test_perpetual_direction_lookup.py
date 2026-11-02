"""Lossless root rendering must share the exact already-bound base-rate original."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any

import pytest

from packages.runtime_adapters.dsh_runtime.perpetual_profile import (
    _root_material_view,  # pyright: ignore[reportPrivateUsage]
)


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fixture() -> dict[str, Any]:
    parent = {"ref": "admission-original", "hash": "a" * 64}
    method_ref = {"ref": "comparison-method-original", "hash": "b" * 64}
    method = {"schema_version": "perpetual-comparison-method.v1", "source_bundle": {"files": {}}}
    rate = {"status": "unavailable", "unknowns": ["frequency-not-qualified"]}
    wrapper = {
        "schema_version": "perpetual-direction-base-rate-wrapper.v1",
        "parent_ref": parent,
        "child_path": "/direction_base_rate",
        "base_rate": rate,
    }
    rows = []
    for role, body, original in (
        ("comparison_method", method, method_ref),
        ("direction_base_rate", wrapper, parent),
    ):
        raw = canonical(body)
        rows.append(
            {
                "role": role,
                "source_kind": "server_material",
                "original_ref": original,
                "source_ref": {
                    "ref": "review-original:" + role,
                    "hash": hashlib.sha256(raw.encode()).hexdigest(),
                },
                "body_json": raw,
            }
        )
    return {
        "comparison_method": method,
        "method_ref": method_ref,
        "direction_base_rate": rate,
        "direction_base_rate_ref": parent,
        "review_originals": {"originals": rows},
    }


def test_rendered_rate_resolves_to_exact_original_without_mutating_materials() -> None:
    materials = fixture()
    before = deepcopy(materials)
    result = _root_material_view(materials)
    assert result["direction_base_rate"] == {
        "display_only": True,
        "original_lookup": {
            "original_ref": materials["direction_base_rate_ref"],
            "source_ref": materials["review_originals"]["originals"][1]["source_ref"],
            "catalog_pointer": "/review_originals/originals/1/body_json",
            "field": "base_rate",
        },
    }
    assert result["review_originals"] == before["review_originals"]
    assert materials == before
    assert (
        json.loads(result["review_originals"]["originals"][1]["body_json"])["base_rate"]
        == before["direction_base_rate"]
    )


@pytest.mark.parametrize(
    "damage",
    [
        "missing",
        "duplicate",
        "kind",
        "hash",
        "parent",
        "original_ref",
        "path",
        "version",
        "extra",
        "body",
        "noncanonical",
    ],
)
def test_original_mismatch_cannot_create_a_display_lookup(damage: str) -> None:
    materials = fixture()
    rows = materials["review_originals"]["originals"]
    row = rows[1]
    body = json.loads(row["body_json"])
    if damage == "missing":
        rows.pop()
    elif damage == "duplicate":
        rows.append(deepcopy(row))
    elif damage == "kind":
        row["source_kind"] = "frozen_input"
    elif damage == "hash":
        row["source_ref"]["hash"] = "f" * 64
    elif damage == "parent":
        body["parent_ref"] = {"ref": "foreign", "hash": "c" * 64}
    elif damage == "original_ref":
        row["original_ref"] = {"ref": "foreign", "hash": "c" * 64}
    elif damage == "path":
        body["child_path"] = "/foreign"
    elif damage == "version":
        body["schema_version"] = "foreign-wrapper.v1"
    elif damage == "extra":
        body["extra"] = "unbound"
    elif damage == "body":
        body["base_rate"] = {"status": "foreign"}
    elif damage == "noncanonical":
        row["body_json"] = json.dumps(body, indent=2)
    if damage in {"parent", "path", "version", "extra", "body"}:
        row["body_json"] = canonical(body)
        row["source_ref"]["hash"] = hashlib.sha256(row["body_json"].encode()).hexdigest()
    with pytest.raises(ValueError):
        _root_material_view(materials)


def test_no_direction_group_keeps_previous_view() -> None:
    materials = fixture()
    del materials["direction_base_rate"], materials["direction_base_rate_ref"]
    materials["review_originals"]["originals"].pop()
    assert "direction_base_rate" not in _root_material_view(materials)


def extended_fixture() -> dict[str, Any]:
    materials = fixture()
    parent = materials["direction_base_rate_ref"]
    materials["context"] = {"settings_ref": parent}
    for role in ("cost_assumptions", "settings_revision", "policies", "candidate_target"):
        value = (
            {"unknowns": ["preserved"]}
            if role == "policies"
            else {"schema_version": role + ".v1", "value": "exact-original"}
        )
        materials[role] = value
        if role in {"cost_assumptions", "candidate_target"}:
            materials[role + "_ref"] = parent
        raw = canonical(value)
        materials["review_originals"]["originals"].append(
            {
                "role": role,
                "source_kind": "server_material",
                "original_ref": None if role == "policies" else parent,
                "source_ref": {
                    "ref": "review-original:" + role,
                    "hash": hashlib.sha256(raw.encode()).hexdigest(),
                },
                "body_json": raw,
            }
        )
    return materials


@pytest.mark.parametrize(
    "role", ["cost_assumptions", "settings_revision", "policies", "candidate_target"]
)
def test_exact_top_duplicate_uses_catalog_without_changing_originals(role: str) -> None:
    materials = extended_fixture()
    before = deepcopy(materials)
    result = _root_material_view(materials)
    index, row = next(
        (i, value)
        for i, value in enumerate(materials["review_originals"]["originals"])
        if value["role"] == role
    )
    assert result[role] == {
        "display_only": True,
        "original_lookup": {
            "original_ref": row["original_ref"],
            "source_ref": row["source_ref"],
            "catalog_pointer": f"/review_originals/originals/{index}/body_json",
            "field": None,
        },
    }
    assert result["review_originals"] == before["review_originals"]
    assert materials == before


@pytest.mark.parametrize(
    "role", ["cost_assumptions", "settings_revision", "policies", "candidate_target"]
)
@pytest.mark.parametrize("damage", ["original_ref", "body", "hash", "duplicate", "schema"])
def test_each_added_lookup_rejects_mismatched_original(role: str, damage: str) -> None:
    materials = extended_fixture()
    rows = materials["review_originals"]["originals"]
    row = next(value for value in rows if value["role"] == role)
    if damage == "original_ref":
        row["original_ref"] = {"ref": "foreign", "hash": "e" * 64}
    elif damage == "hash":
        row["source_ref"]["hash"] = "f" * 64
    elif damage == "duplicate":
        rows.append(deepcopy(row))
    else:
        body = json.loads(row["body_json"])
        body["schema_version" if damage == "schema" else "value"] = "foreign"
        row["body_json"] = canonical(body)
        row["source_ref"]["hash"] = hashlib.sha256(row["body_json"].encode()).hexdigest()
    with pytest.raises(ValueError):
        _root_material_view(materials)
