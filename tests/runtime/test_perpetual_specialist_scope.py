"""Pure D tests for first-pass ownership; no auth, DB, provider or service."""

from __future__ import annotations

import json
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import pytest

from packages.runtime_adapters.dsh_runtime import perpetual_specialists as helper

# Recorded R4 first-user/tool case; exact source identities retained in the task report.
R4_MACRO_FIRST_USER = "macro first-pass slots DGS10/DXY and SPX/VIX"
R4_MACRO_FIRST_REQUIREMENTS = ["macro_transmission", "cross_asset_confirmation"]
R4_MACRO_SECOND_TURN = "official.macro requirement usd_reserve_balances: WRESBAL DFII10 T10YIE"
BASELINE_POSITIONING = {
    "brief": "Independent positioning specialist and opposing-mechanism researcher. "
    "First pass reads only the frozen positioning group, exact target context "
    "and owned declared capability slots. Challenge leveraged flow "
    "explanations, crowding, funding, OI and conditional qualification. "
    "Distinguish reference estimates from qualified probabilities. Do not "
    "read macro inputs or the other child opinion first. Return cited "
    "opposing mechanisms, crowding state, why, and unknowns; never invent a "
    "signal.",
    "material_keys": ["positioning_conditional"],
    "role": "positioning",
}
BASELINE_CROSS_REVIEW = {
    "before_synthesis": True,
    "instructions": "After BOTH independent first-pass results terminate, continue "
    "each same child session with the other first-pass result and the "
    "cited opposite material. Ask each to challenge timing, causal "
    "attribution, missing evidence and probability adjustments; retain "
    "disagreements. Await both cross-review results before synthesis.",
    "reuse_first_pass_sessions": True,
}


def request(*ids: str) -> SimpleNamespace:
    budget = {
        "max_tool_calls": 100,
        "max_subagents": 6,
        "total_deadline_seconds": 3600,
        "per_model_step_timeout_seconds": 600,
    }
    def dump(**kwargs: Any) -> dict[str, int]:
        return deepcopy(budget)

    return SimpleNamespace(
        execution_budget=SimpleNamespace(model_dump=dump),
        evidence_requirements=[SimpleNamespace(requirement_id=x) for x in ids],
        allowed_capabilities=["market.cross_asset", "official.macro", "market.crypto_crowding"],
    )


def render(req: Any, materials: dict[str, Any] | None = None) -> str:
    return helper.specialist_delegation(
        req,
        {
            "macro_liquidity_context": {"status": "available"},
            "positioning_conditional": {"status": "unavailable"},
        }
        if materials is None
        else materials,
    )


def plan(req: Any, materials: dict[str, Any] | None = None) -> dict[str, Any]:
    return json.loads(render(req, materials).split("MACRO_POSITIONING_DELEGATION=", 1)[1])


def test_actual_r4_contradiction_macro_no_longer_receives_legacy_acquisition_assignment() -> None:
    assert "SPX" in R4_MACRO_FIRST_USER
    ids = R4_MACRO_FIRST_REQUIREMENTS
    req = request(*ids)
    result = plan(req)
    macro = result["first_pass"][0]["brief"]
    assert "owned declared capability slots" not in macro
    assert "no legacy live acquisition assignment" in macro
    assert "original catalog citations" in macro
    assert result["root_owned_requirement_ids"] == ids
    assert "ROOT independently completes root_owned_requirement_ids" in render(req)


@pytest.mark.parametrize(
    ("ids", "expected"),
    [
        ([], []),
        (["event_identity", "macro_transmission"], ["macro_transmission"]),
        (
            ["cross_asset_confirmation", "usd_reserve_balances", "macro_transmission"],
            ["cross_asset_confirmation", "usd_reserve_balances", "macro_transmission"],
        ),
        (
            [
                "macro_transmission_extra",
                "Macro_transmission",
                "cross_asset_confirmation_old",
                "usd_reserve_balances_extra",
            ],
            [],
        ),
    ],
)
def test_root_ownership_is_only_exact_declared_ids_without_invented_requirements(
    ids: list[str], expected: list[str]
) -> None:
    assert plan(request(*ids))["root_owned_requirement_ids"] == expected


def test_request_capabilities_budget_and_requirement_objects_are_not_mutated() -> None:
    req = request("macro_transmission", "event_identity", "cross_asset_confirmation")
    before = (
        list(req.allowed_capabilities),
        [x.requirement_id for x in req.evidence_requirements],
        req.execution_budget.model_dump(),
    )
    result = plan(req)
    assert before == (
        req.allowed_capabilities,
        [x.requirement_id for x in req.evidence_requirements],
        req.execution_budget.model_dump(),
    )
    assert result["budget"] == before[2]


def test_changed_delegation_semantics_have_an_explicit_plan_version() -> None:
    assert (
        plan(request("macro_transmission"))["schema_version"]
        == "native-macro-positioning-delegation.v2"
    )


def test_actual_macro_second_turn_does_not_gain_external_acquisition_during_cross_review() -> None:
    actual = R4_MACRO_SECOND_TURN
    assert "T10YIE" in actual and "usd_reserve_balances" in actual
    result = plan(request("usd_reserve_balances"))
    macro = result["first_pass"][0]["brief"]
    assert "including cross-review continuations" in macro
    assert "Do not call market, official or web acquisition routes" in macro
    assert "Pure skill instructions are allowed" in macro
    assert "both first-pass results" in macro and "frozen opposite material" in macro
    assert result["root_owned_requirement_ids"] == ["usd_reserve_balances"]


def test_root_retains_other_unassigned_canonical_responsibilities() -> None:
    text = render(request("usd_reserve_balances", "event_identity"))
    assert "ROOT retains responsibility for all other canonical requirements" in text


def test_root_responsibility_does_not_rewrite_canonical_actor_or_routes() -> None:
    req = request("macro_transmission")
    req.evidence_requirements[0].actor_id = "canonical-original-actor"
    text = render(req)
    assert "does not rewrite canonical actor_id or allowed capability routes" in text
    assert req.evidence_requirements[0].actor_id == "canonical-original-actor"


def test_positioning_brief_cross_review_and_old_shape_remain_exact() -> None:
    req = request("macro_transmission", "cross_asset_confirmation")
    materials: dict[str, Any] = {"macro_liquidity_context": {}, "positioning_conditional": {}}
    before: dict[str, Any] = {
        "first_pass": [None, BASELINE_POSITIONING],
        "cross_review": BASELINE_CROSS_REVIEW,
        "budget": req.execution_budget.model_dump(),
    }
    after = plan(req, materials)
    assert after["first_pass"][1] == before["first_pass"][1]
    assert after["cross_review"] == before["cross_review"]
    assert after["budget"] == before["budget"]
    assert after["tool"] == "subagent"
    assert [r["role"] for r in after["first_pass"]] == ["macro_liquidity", "positioning"]
    assert after["first_pass"][0]["material_keys"] == ["macro_liquidity_context"]
    assert "existing independent publication reviewer" in render(req)
    assert "Do not send the complete material block to either first-pass child" in render(req)


@pytest.mark.parametrize("materials", [{}, {"base_probabilities": None}, {"unrelated": {}}])
def test_old_materials_without_new_groups_still_return_empty(materials: dict[str, Any]) -> None:
    assert render(request("macro_transmission"), materials) == ""


@pytest.mark.parametrize("key", ["macro_liquidity_context", "positioning_conditional"])
def test_missing_one_material_preserves_explicit_gap_and_two_existing_roles(key: str) -> None:
    req = request("event_identity")
    text = render(req, {key: {"status": "unavailable"}})
    result = json.loads(text.split("MACRO_POSITIONING_DELEGATION=", 1)[1])
    assert len(result["first_pass"]) == 2
    assert "A missing material or remaining allowance is an explicit gap" in text
