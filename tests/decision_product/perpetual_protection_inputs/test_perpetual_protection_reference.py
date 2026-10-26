"""Actual BTC07 close originals, only research as-of statistics, never fresh quotes."""

from __future__ import annotations

import json
from copy import deepcopy
from decimal import Decimal, localcontext
from typing import Any

import pytest

from .support import ROOT, SOURCE_ROOT, load


def window() -> dict[str, Any]:
    fixture = json.loads((ROOT / "fixtures/btc07-close-and-instrument.original.json").read_bytes())
    return json.loads(fixture["catalog_rows"]["close_window"]["body_json"])


def helper() -> Any:
    relative = "packages/kernel/decision_hub_kernel/ports/perpetual_protection_reference.py"
    assert (SOURCE_ROOT / relative).exists(), "close protection-reference projection is missing"
    return load(relative)


def test_actual_close_originals_have_exact_asof_reference_and_traceable_ranges() -> None:
    original = window()
    before = deepcopy(original)
    result = helper().derive_close_protection_reference(original)
    series = original["price_series"]
    prices = series["prices"]
    assert result["source_window_hash"] == original["window_hash"]
    reference = result["as_of_close_reference"]
    assert reference["price"] == prices[-1] and reference["price_index"] == 1440
    assert reference["close_at"] == series["last_close_at"]
    assert reference["as_of"] == original["as_of"]
    assert reference["price_type"] == "confirmed_perpetual_trade_1m_close"
    assert reference["fresh_executable_quote"] is False
    assert result["sigma24"] == original["sigma24"]
    assert [row["close_count"] for row in result["close_ranges"]] == [61, 241, 1441]
    for row, minutes in zip(result["close_ranges"], [60, 240, 1440], strict=True):
        values = list(map(Decimal, prices[-minutes - 1 :]))
        last = values[-1]
        assert row["start_index"] == 1440 - minutes and row["end_index"] == 1440
        assert Decimal(row["minimum_close"]) == min(values)
        assert Decimal(row["maximum_close"]) == max(values)
        with localcontext() as context:
            context.prec = 50
            assert Decimal(row["distance_to_min_fraction"]) == (last - min(values)) / last
            assert Decimal(row["distance_to_max_fraction"]) == (max(values) - last) / last
    assert not {"d_SL", "d_TP", "ATR", "first_touch_probability"} & result.keys()
    assert original == before


@pytest.mark.parametrize("field", ["grid_seconds", "row_locators", "prices"])
def test_broken_series_cannot_become_a_supported_distance_basis(field: str) -> None:
    original = window()
    if field == "grid_seconds":
        original["price_series"][field] = 300
    else:
        original["price_series"][field].pop()
    with pytest.raises(ValueError, match="protection_reference"):
        helper().derive_close_protection_reference(original)


def test_native_material_projection_preserves_the_actual_old_catalog_body() -> None:
    from datetime import datetime, timedelta

    helper()
    native = window()
    series = native["price_series"]
    raw = {
        key: value
        for key, value in native.items()
        if key not in {"price_series", "threshold_method"}
    }
    first = datetime.fromisoformat(series["first_close_at"].replace("Z", "+00:00"))
    raw["closes"] = [
        dict(
            series["page_originals"][page],
            price=price,
            row_index=row,
            close_at=(first + timedelta(minutes=index))
            .isoformat(timespec="microseconds")
            .replace("+00:00", "Z"),
        )
        for index, (price, (page, row)) in enumerate(
            zip(series["prices"], series["row_locators"], strict=True)
        )
    ]
    binding = load("packages/kernel/decision_hub_kernel/application/perpetual_research_binding.py")
    result = binding._native_window(raw)
    assert result == native
    assert "protection_reference" not in result
