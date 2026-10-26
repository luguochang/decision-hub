"""Exercise the original prompt builder with unchanged typed protocol fixtures."""

from __future__ import annotations

import json

import pytest

from .support import load, synthetic_fixture


def prompt() -> str:
    profile = load("packages/runtime_adapters/dsh_runtime/perpetual_profile.py")
    from packages.contracts_py.decision_hub_contracts import ResearchSessionRequest

    fixture = synthetic_fixture("synthetic-prompt-input.json")
    request = ResearchSessionRequest.model_validate(fixture["request"])
    return profile.build_perpetual_prompt(
        request, request.model_dump_json(), "", fixture["materials"]
    )


@pytest.mark.parametrize(
    "required",
    [
        "perp_trade_price",
        "close_protection_reference",
        "instrument_contract.tick_sz",
        "close-derived volatility or range may justify subjective distances",
        "never turns a historical close into a current trade price",
        "not ATR",
        "inner raw capture ref is traceability only",
    ],
)
def test_prompt_points_to_available_originals_without_inventing_protection(required: str) -> None:
    assert required in prompt()


def test_summary_is_display_only_and_points_to_the_exact_old_close_catalog_body() -> None:
    from copy import deepcopy

    from packages.kernel.decision_hub_kernel.application.research_publication_binding import (
        observation_json,
        observation_sha,
    )

    from .support import ROOT

    profile = load("packages/runtime_adapters/dsh_runtime/perpetual_profile.py")
    fixture = json.loads((ROOT / "fixtures/btc07-close-and-instrument.original.json").read_bytes())
    close = fixture["catalog_rows"]["close_window"]
    method = dict(source_bundle="controlled wrapper, not a claimed historical method")
    method_ref = dict(ref="controlled:method", hash=observation_sha(method))
    method_row = dict(
        role="comparison_method",
        source_kind="server_material",
        body_json=observation_json(method),
        original_ref=method_ref,
        source_ref=dict(ref="controlled:method-body", hash=observation_sha(method)),
    )
    materials = dict(
        comparison_method=method,
        method_ref=method_ref,
        close_window=json.loads(close["body_json"]),
        review_originals=dict(originals=[method_row, close]),
    )
    before = deepcopy(materials)
    result = profile._root_material_view(materials)
    view = result["close_protection_reference"]
    assert view["display_only"] is True
    assert view["original_lookup"] == result["close_window"]["original_lookup"]
    assert view["statistics"]["source_window_hash"] == materials["close_window"]["window_hash"]
    assert view["statistics"]["as_of_close_reference"]["fresh_executable_quote"] is False
    assert materials == before
    assert result["review_originals"]["originals"][1]["body_json"] == close["body_json"]
