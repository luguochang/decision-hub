"""Concrete draft guidance preserves the existing complete-authoring contract."""
from __future__ import annotations

from packages.runtime_adapters.dsh_runtime.perpetual_specialist_selectors import (
    specialist_delegation_v3,
)
from packages.runtime_adapters.dsh_runtime.perpetual_specialists import specialist_delegation
from tests.runtime.specialist_v3_fixtures import make_request, make_v3_materials


def instructions() -> str:
    request = make_request()
    return specialist_delegation_v3(request, make_v3_materials(request)).split(
        "MACRO_POSITIONING_DELEGATION=", 1)[0]


def test_complete_v1_original_guidance_is_preserved_before_new_instructions() -> None:
    request = make_request()
    materials = make_v3_materials(request)
    old_complete = specialist_delegation(request, materials).split(
        "Before any peer send_message", 1)[0]
    assert instructions().startswith(old_complete)
    assert "every required field and required ref occurrence" in instructions()
    assert "Do not merge distinct assumptions" in instructions()


def test_field_targets_are_soft_and_not_a_schema_or_budget_relaxation() -> None:
    text = instructions()
    assert "18-21KB is a soft authoring target" in text
    assert "not a token-fit guarantee, schema limit" in text
    assert "complete semantics always win" in text
    assert "actual output limit, reasoning setting, tools, cost and deadline are unchanged" in text
    assert "do not invent conditions, invalidation or unknowns fields" in text
    assert "formulas, tick rounding, entry trigger" in text
    assert "publication-anchor time exit" in text


def test_real_r7_fill_role_and_no_change_unit_mistakes_are_explicit() -> None:
    text = instructions()
    assert "fill_ref has no local-assumption branch" in text
    assert "absent a real authenticated fill original, use null" in text
    assert "fill_weight_assumption is not a basis" in text
    assert "including no_change keeps quantity_before=null and quantity_after=null" in text
    assert "nonnull research unit amount from the original cost binding" in text
    assert "Unknown account or position is not zero" in text


def test_concision_never_erases_reference_or_conditional_target_identity() -> None:
    text = instructions()
    assert "Do not shorten hashes, use ref aliases, delete required ref occurrences" in text
    assert "unavailable outcome_given_occurrence keeps the exact event_definition_ref" in text
    assert (
        "one actual prepare, the original independent review and approved-handle finalize"
    ) in text
