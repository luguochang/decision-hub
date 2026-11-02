"""Canonical synthetic source rows for pure V3 prompt tests, not runtime evidence."""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any

from packages.contracts_py.decision_hub_contracts import ResearchSessionRequest
from packages.kernel.decision_hub_kernel.application.research_request_identity import (
    research_request_hash,
)


def canonical(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def make_request() -> ResearchSessionRequest:
    from tests.runtime.test_perpetual_research_content import (
        _request,  # pyright: ignore[reportPrivateUsage]
    )

    original = _request()
    template = original.evidence_requirements[0]
    ids = ["event_identity", "macro_transmission", "cross_asset_confirmation",
           "usd_reserve_balances", "derivatives_crowding"]
    updated = original.model_copy(update={
        "evidence_requirements": [
            template.model_copy(update={"requirement_id": key}) for key in ids
        ],
        "output_schema_ref": (
            "decision_product_v2.schema.yaml#/$defs/research_decision_synthesis_v2"
        ),
    })
    return ResearchSessionRequest.model_validate(updated.model_dump(mode="json"))


def refresh_body(row: dict[str, Any], body: dict[str, Any]) -> None:
    row["body_json"] = canonical(body)
    row["source_ref"]["hash"] = hashlib.sha256(row["body_json"].encode("utf-8")).hexdigest()


def make_v3_materials(
    request: ResearchSessionRequest, existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    materials = deepcopy(existing) if existing is not None else {}
    materials.setdefault(
        "macro_liquidity_context", {"status": "unavailable", "known": "synthetic"}
    )
    materials.setdefault(
        "positioning_conditional", {"status": "not_qualified", "known": "synthetic"}
    )
    parent = {"ref": "perp_admission_" + "a" * 64, "hash": "b" * 64}
    rows = []
    for key in ("macro_liquidity_context", "positioning_conditional"):
        body = {"schema_version": "perpetual-optional-research-original.v1",
                "parent_ref": parent, "child_path": "/" + key, key: materials[key]}
        row = {"source_ref": {"ref": "review-original:server_material:" + key, "hash": ""},
               "original_ref": deepcopy(parent), "source_kind": "server_material",
               "role": key, "body_json": ""}
        refresh_body(row, body)
        rows.append(row)
    materials["review_originals"] = {
        "schema_version": "decision-review-originals.v1", "run_id": request.run_id,
        "request_hash": research_request_hash(request),
        "as_of": request.pit_cutoff_at.isoformat().replace("+00:00", "Z"), "originals": rows,
    }
    return materials
