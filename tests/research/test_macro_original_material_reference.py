"""Portable macro-column capacity regression and exact source-byte recovery."""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any

import pytest

from packages.kernel.decision_hub_kernel.ports.perpetual_materials_view import (
    encode_materials_view,
    expand_materials_view,
)

KEY = "macro_event_columns_view"
ERROR = "perpetual_materials_view_invalid"


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def catalog_row(role: str, body: dict[str, Any], parent: dict[str, str]) -> dict[str, Any]:
    text = canonical(body)
    return dict(role=role, source_kind="server_material", original_ref=parent,
                source_ref=dict(ref="review-original:" + role, hash=digest(text)), body_json=text)


def portable_material() -> dict[str, Any]:
    parent = dict(ref="unsigned-budget-macro-parent", hash="a" * 64)
    calendar = dict(schema_version="perpetual-research-event-calendar.v1",
                    events_columns=["event_key", "family", "phase", "gaps", "time_precision",
                                    "card_state", "literal"], events=[
        ["fixture:" + str(index), "michigan_sentiment", None if index % 3 == 0 else "preliminary",
         ["expected_unknown", "phase_measurement_unavailable", "来源仍有缺口"],
         "date", "planned_date", [None, False, 0, 0.0, -0.0, 1.25, "雪", {}, {"missing": None}]]
        for index in range(180)
    ])
    context = dict(schema_version="perpetual-macro-context.v1", event_catalog=calendar,
                   event_titles={"fixture:0": "官方标题：甲", "fixture:1": "官方标题：乙"})
    wrapper = dict(schema_version="perpetual-optional-research-original.v1", parent_ref=parent,
                   child_path="/macro_liquidity_context", macro_liquidity_context=context)
    macro = catalog_row("macro_liquidity_context", wrapper, parent)
    padding = catalog_row("comparison_method", {"source_code": "x" * 230_000}, parent)
    return dict(admission_ref=dict(ref="admission", hash="b" * 64),
                task_binding_ref=dict(ref="task", hash="c" * 64),
                macro_liquidity_context_ref=parent,
                macro_liquidity_context=dict(display_only=True, original_lookup={
                    "catalog_pointer": "/review_originals/originals/1/body_json",
                    "field": "macro_liquidity_context", "original_ref": parent,
                    "source_ref": macro["source_ref"]}),
                review_originals=dict(run_id="run-portable", request_hash="d" * 64,
                                      originals=[padding, macro]))


def test_complete_macro_calendar_fits_by_sharing_repeated_columns_without_losing_bytes() -> None:
    original = portable_material()
    assert len(canonical(original).encode("utf-8")) > 256_000
    encoded = encode_materials_view(original)
    assert len(canonical(encoded).encode("utf-8")) <= 256_000
    assert KEY in encoded
    assert "来源仍有缺口" in canonical(encoded)
    assert "官方标题：甲" in canonical(encoded)
    expanded = expand_materials_view(encoded, run_id="run-portable")
    assert expanded == original
    for row in expanded["review_originals"]["originals"]:
        assert digest(row["body_json"]) == row["source_ref"]["hash"]
    assert original == portable_material()


@pytest.mark.parametrize("fault", [
    "bool", "negative", "range", "row_length", "missing_column", "duplicate_value",
    "duplicate_column", "unused_value", "nonencoded_body", "run", "admission", "task",
    "parent", "source", "hash", "cycle", "version", "column_bool", "catalog_bool",
    "catalog_index", "request", "caller_run",
])
def test_macro_column_decoder_rejects_corruption_or_foreign_binding(fault: str) -> None:
    view = encode_materials_view(portable_material())
    protocol = view[KEY]
    calendar = view["review_originals"]["originals"][1]["body_json"][
        "macro_liquidity_context"]["event_catalog"]
    column = protocol["columns"][0]
    index = column["column_index"]
    if fault in {"bool", "negative", "range"}:
        calendar["events"][0][index] = {"bool": True, "negative": -1, "range": 10000}[fault]
    elif fault == "row_length":
        calendar["events"][0].append(None)
    elif fault == "column_bool":
        column["column_index"] = True
    elif fault == "catalog_bool":
        protocol["catalog_index"] = True
    elif fault == "catalog_index":
        protocol["catalog_index"] = 0
    elif fault == "request":
        protocol["request_hash"] = "0" * 64
    elif fault == "missing_column":
        calendar["events_columns"].remove(column["column_name"])
    elif fault == "duplicate_value":
        column["values"].append(deepcopy(column["values"][0]))
    elif fault == "duplicate_column":
        protocol["columns"].append(deepcopy(column))
    elif fault == "unused_value":
        column["values"].append("not present in any source row")
    elif fault == "nonencoded_body":
        calendar["events"][0][-1][0] = "tampered null"
    elif fault == "run":
        protocol["run_id"] = "run-foreign"
    elif fault in {"admission", "task"}:
        protocol[fault + ("_binding_ref" if fault == "task" else "_ref")]["ref"] = "foreign"
    elif fault == "parent":
        protocol["original_ref"]["ref"] = "foreign"
    elif fault == "source":
        protocol["source_ref"]["ref"] = "another-original"
    elif fault == "hash":
        protocol["source_ref"]["hash"] = "0" * 64
    elif fault == "cycle":
        calendar["events"][0][index] = {KEY: 0}
    elif fault == "caller_run":
        with pytest.raises(ValueError, match=ERROR):
            expand_materials_view(view, run_id="run-other-caller")
        return
    else:
        protocol["schema_version"] = "unknown"
    with pytest.raises(ValueError, match=ERROR):
        expand_materials_view(view, run_id="run-portable")


def test_legacy_catalog_protocol_without_macro_column_key_still_restores_exact_bytes() -> None:
    original = portable_material()
    original["review_originals"]["originals"].pop()
    assert expand_materials_view(encode_materials_view(original), run_id="run-portable") == original
    assert expand_materials_view(original, run_id="run-portable") is original


def test_noncanonical_or_unknown_macro_body_is_unchanged_by_the_new_codec() -> None:
    from packages.kernel.decision_hub_kernel.ports.perpetual_macro_material_view import (
        encode_macro_event_columns,
    )

    for body in ('{"not_canonical": true}', '{"opaque":true}', '"plain legacy text"'):
        original = portable_material()
        row = original["review_originals"]["originals"][1]
        row["body_json"] = body
        row["source_ref"]["hash"] = digest(body)
        assert encode_macro_event_columns(original) is original


@pytest.mark.parametrize("fault", ["null_catalog", "list_catalog", "scalar_row"])
def test_malformed_catalog_types_are_rejected_with_the_bounded_codec_error(fault: str) -> None:
    view = encode_materials_view(portable_material())
    if fault == "null_catalog":
        view["review_originals"] = None
    elif fault == "list_catalog":
        view["review_originals"] = []
    else:
        view["review_originals"]["originals"] = [0]
    with pytest.raises(ValueError, match=ERROR):
        expand_materials_view(view, run_id="run-portable")


def test_encoded_values_preserve_missing_null_boolean_and_numeric_json_distinctions() -> None:
    original = portable_material()
    row = original["review_originals"]["originals"][1]
    wrapper = json.loads(row["body_json"])
    values = [None, False, 0, 0.0, 1, 1.0, -0.0, "雪", {}, {"missing": None}]
    for index, event in enumerate(wrapper["macro_liquidity_context"]["event_catalog"]["events"]):
        event[2] = values[index % len(values)]
    row["body_json"] = canonical(wrapper)
    row["source_ref"]["hash"] = digest(row["body_json"])
    displayed = encode_materials_view(original)
    phase = next(table for table in displayed[KEY]["columns"] if table["column_name"] == "phase")
    assert [canonical(value) for value in phase["values"]] == [canonical(value) for value in values]
    expanded = expand_materials_view(displayed, run_id="run-portable")
    assert expanded["review_originals"]["originals"][1]["body_json"] == row["body_json"]
