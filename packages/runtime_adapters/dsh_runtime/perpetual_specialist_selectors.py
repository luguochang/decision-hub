"""V3 specialist intent selectors; the Host owns authenticated data delivery."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from packages.contracts_py.decision_hub_contracts import ResearchSessionRequest
from packages.contracts_py.decision_hub_contracts.generated.decision_product_v2 import (
    DecisionReviewOriginalsV1,
)
from packages.kernel.decision_hub_kernel.application.research_request_identity import (
    research_request_hash,
)

from .perpetual_draft_authoring import ADDITIONAL_AUTHORING_GUIDANCE
from .perpetual_specialists import specialist_delegation

_PLAN = "MACRO_POSITIONING_DELEGATION="
_ROLES = {
    "macro_liquidity": "macro_liquidity_context",
    "positioning": "positioning_conditional",
}
_ERROR = "perpetual_specialist_v3_catalog_invalid"

_EXECUTION = (
    "Native specialist selector protocol v3. The plan's first_pass briefs and "
    "cross_review instructions declare responsibilities, not tool message bodies. "
    "For each selectors.first_pass row, use the existing subagent tool with "
    "description='decision-hub-specialist:'+role, prompt equal to that row's exact "
    "canonical selector string, and run_in_background=true. Do not append a free "
    "brief, another JSON object, material, summary, scalar or acquired evidence. "
    "The trusted Host supplies the fixed brief, exact target and complete own "
    "frozen group. Do not send the complete material block to either first-pass child. "
    "Retain both actual returned session IDs. After BOTH independent first-pass "
    "completed notices, send each selectors.peer_review string unchanged as the "
    "existing send_message.message to that role's original actual session. The "
    "message is only the selector, not copied report text. The Host supplies only "
    "the two completed first-pass original outputs and the designated frozen "
    "opposite group, preserving refs, hashes and timestamps. Await both actual "
    "peer completions before synthesis, retain disagreements, and keep every "
    "started child turn terminal before prepare/finalize. Missing delivery or "
    "remaining allowance is an explicit gap, never a claimed completed role. "
    "Before any peer send_message to either child, apply peer_input_policy. "
    "Do not append ROOT new acquisitions or outside third-party reports, including "
    "no-ID scalar summaries or paraphrases, even when ROOT acquired them legally. "
    "ROOT new acquisitions are for ROOT synthesis only, never specialist peer "
    "inputs. Do not merge them into first-pass outputs or frozen groups. "
    "ROOT independently completes root_owned_requirement_ids using the original "
    "request actor_id and exact allowed routes; never delegate these acquisitions "
    "to the macro child in any turn or drop them. ROOT retains responsibility for "
    "all other canonical requirements not assigned to positioning. This execution "
    "ownership does not rewrite canonical actor_id or allowed capability routes. "
    "The Host assigns only the exact declared derivatives_crowding requirement "
    "and its original routes to positioning, when present. Keep original tool, "
    "subagent, cost and deadline budgets and the existing independent publication "
    "reviewer. A missing material or remaining allowance is an explicit gap.\n"
)


def _canonical(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(_ERROR)
    return value


def _reference(value: Any) -> dict[str, str]:
    row = _object(value)
    if (set(row) != {"ref", "hash"} or not isinstance(row["ref"], str)
            or not 1 <= len(row["ref"]) <= 256 or row["ref"].strip() != row["ref"]
            or not isinstance(row["hash"], str)
            or re.fullmatch("[a-f0-9]{64}", row["hash"]) is None):
        raise ValueError(_ERROR)
    return {"ref": row["ref"], "hash": row["hash"]}


def _optional_original(row: dict[str, Any], key: str) -> dict[str, Any]:
    if set(row) != {"source_ref", "original_ref", "source_kind", "role", "body_json"}:
        raise ValueError(_ERROR)
    reference = _reference(row["source_ref"])
    parent = _reference(row["original_ref"])
    raw = row["body_json"]
    if not isinstance(raw, str) or row["source_kind"] != "server_material":
        raise ValueError(_ERROR)
    body = _object(json.loads(raw))
    if (set(body) != {"schema_version", "parent_ref", "child_path", key}
            or body["schema_version"] != "perpetual-optional-research-original.v1"
            or body["child_path"] != "/" + key or body["parent_ref"] != parent
            or row["role"] != key or _canonical(body) != raw
            or hashlib.sha256(raw.encode("utf-8")).hexdigest() != reference["hash"]):
        raise ValueError(_ERROR)
    return body


def _selected_originals(
    request: ResearchSessionRequest, materials: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]] | None:
    raw_catalog = materials.get("review_originals")
    catalog = raw_catalog if isinstance(raw_catalog, dict) else {}
    raw_rows = catalog.get("originals")
    rows = raw_rows if isinstance(raw_rows, list) else []
    has_group = any(key in materials for key in _ROLES.values()) or any(
        isinstance(row, dict) and row.get("role") in _ROLES.values() for row in rows
    )
    if not has_group:
        return None
    if (set(catalog) != {"schema_version", "run_id", "request_hash", "as_of", "originals"}
            or catalog["schema_version"] != "decision-review-originals.v1"
            or catalog["run_id"] != request.run_id
            or catalog["request_hash"] != research_request_hash(request)
            or not isinstance(raw_rows, list)
            or len(_canonical(catalog).encode("utf-8")) > 640_000):
        raise ValueError(_ERROR)
    DecisionReviewOriginalsV1.model_validate(catalog)
    selected: dict[str, dict[str, Any]] = {}
    references: set[str] = set()
    for value in rows:
        row = _object(value)
        reference = _canonical(_reference(row.get("source_ref")))
        if reference in references:
            raise ValueError(_ERROR)
        references.add(reference)
        key = row.get("role")
        if isinstance(key, str) and key in _ROLES.values():
            if key in selected:
                raise ValueError(_ERROR)
            _optional_original(row, key)
            selected[key] = row
    if (set(selected) != set(_ROLES.values())
            or sum(len(row["body_json"].encode("utf-8")) for row in selected.values()) > 256_000):
        raise ValueError(_ERROR)
    return catalog, selected


def _selectors(
    request: ResearchSessionRequest, catalog: dict[str, Any], rows: dict[str, dict[str, Any]],
) -> dict[str, list[dict[str, str]]]:
    return {
        stage: [
            {"role": role, "selector": _canonical({
                "schema_version": "decision-hub-specialist-selector.v1",
                "stage": stage,
                "role": role,
                "run_id": request.run_id,
                "request_hash": catalog["request_hash"],
                "material_ref": _reference(rows[key]["source_ref"]),
            })}
            for role, key in _ROLES.items()
        ]
        for stage in ("first_pass", "peer_review")
    }


def specialist_delegation_v3(request: ResearchSessionRequest, materials: dict[str, Any]) -> str:
    selected = _selected_originals(request, materials)
    if selected is None:
        return ""
    catalog, rows = selected
    # Reuse the explicit legacy plan data, not its free-brief tool instructions.
    scoped = dict(materials)
    scoped.update({key: _optional_original(row, key)[key] for key, row in rows.items()})
    legacy = specialist_delegation(request, scoped)
    prefix, delimiter, encoded = legacy.partition(_PLAN)
    complete, peer_marker, _ = prefix.partition("Before any peer send_message")
    if not delimiter or not peer_marker or not complete.startswith("CONCISE_DRAFT_AUTHORING="):
        raise ValueError("perpetual_specialist_v3_legacy_policy_unavailable")
    plan = _object(json.loads(encoded))
    plan["schema_version"] = "native-macro-positioning-delegation.v3"
    plan["selectors"] = _selectors(request, catalog, rows)
    return complete + ADDITIONAL_AUTHORING_GUIDANCE + _EXECUTION + _PLAN + _canonical(plan) + "\n"
