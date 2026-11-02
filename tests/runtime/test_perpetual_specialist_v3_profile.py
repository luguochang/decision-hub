"""Exercise the current prompt entry, not just the standalone selector helper."""
from __future__ import annotations

import json
from typing import Any

import pytest

from packages.runtime_adapters.dsh_runtime import perpetual_specialist_selectors as selectors
from tests.runtime.specialist_v3_fixtures import make_request, make_v3_materials
from tests.runtime.test_perpetual_research_content import (
    FIXTURE,
    _profile,  # pyright: ignore[reportPrivateUsage]
)


def test_current_profile_calls_strict_v3_and_keeps_exact_original_materials(
    monkeypatch: Any,
) -> None:
    request = make_request()
    materials = make_v3_materials(
        request, json.loads(FIXTURE.read_bytes())["options"]["binding"])
    original = selectors.specialist_delegation_v3
    seen = []

    def observe(req: Any, values: dict[str, Any]) -> str:
        seen.append((req, values))
        return original(req, values)

    monkeypatch.setattr(selectors, "specialist_delegation_v3", observe)
    text = _profile().build_perpetual_prompt(request, request.model_dump_json(), "{}", materials)
    assert seen == [(request, materials)]
    plan = json.loads(text.split("MACRO_POSITIONING_DELEGATION=", 1)[1].split("\n", 1)[0])
    assert plan["schema_version"] == "native-macro-positioning-delegation.v3"
    assert "BEGIN_FROZEN_PERPETUAL_MATERIALS_JSON" in text
    for row in materials["review_originals"]["originals"]:
        assert row["source_ref"]["hash"] in text


def test_current_profile_rejects_groups_without_original_catalog() -> None:
    request = make_request()
    materials = json.loads(FIXTURE.read_bytes())["options"]["binding"]
    materials.update(macro_liquidity_context={"status": "unavailable"},
                     positioning_conditional={"status": "not_qualified"})
    with pytest.raises(ValueError, match="perpetual_specialist_v3_catalog_invalid"):
        _profile().build_perpetual_prompt(request, request.model_dump_json(), "{}", materials)
