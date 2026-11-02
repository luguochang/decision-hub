"""Share a display duplicate only after proving its complete catalog original."""
from __future__ import annotations

import hashlib
import json
from typing import Any


def _canonical(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _parent(role: str, materials: dict[str, Any]) -> Any:
    if role == "settings_revision":
        return materials["context"]["settings_ref"]
    return None if role == "policies" else materials[role + "_ref"]


def _lookup(role: str, materials: dict[str, Any]) -> dict[str, Any]:
    error = "perpetual_material_prompt_original_mismatch"
    rows = materials["review_originals"]["originals"]
    matches = [(index, row) for index, row in enumerate(rows)
               if row.get("source_kind") == "server_material"
               and row.get("role") == role]
    if len(matches) != 1:
        raise ValueError(error)
    index, row = matches[0]
    raw = row["body_json"]
    body = json.loads(raw)
    parent = _parent(role, materials)
    if (not isinstance(body, dict)
            or row["original_ref"] != parent
            or raw != _canonical(body)
            or hashlib.sha256(raw.encode("utf-8")).hexdigest() != row["source_ref"]["hash"]):
        raise ValueError(error)
    field = None
    if role == "direction_base_rate":
        if (set(body) != {"schema_version", "parent_ref", "child_path", "base_rate"}
                or body["schema_version"] != "perpetual-direction-base-rate-wrapper.v1"
                or body["child_path"] != "/direction_base_rate" or body["parent_ref"] != parent):
            raise ValueError(error)
        field = "base_rate"
    if _canonical(body if field is None else body[field]) != _canonical(materials[role]):
        raise ValueError(error)
    return {
        "display_only": True,
        "original_lookup": {"original_ref": parent, "source_ref": row["source_ref"],
                            "catalog_pointer": f"/review_originals/originals/{index}/body_json",
                            "field": field},
    }


def share_catalog_originals(
    rendered: dict[str, Any], materials: dict[str, Any],
) -> dict[str, Any]:
    view = dict(rendered)
    for role in ("direction_base_rate", "cost_assumptions", "settings_revision",
                 "policies", "candidate_target"):
        if role in materials:
            view[role] = _lookup(role, materials)
    return view
