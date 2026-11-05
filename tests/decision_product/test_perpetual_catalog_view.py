"""Readable originals must fit their existing budget without losing source bytes."""

import copy
import hashlib
import json

import pytest

from packages.kernel.decision_hub_kernel.ports.perpetual_materials_view import (
    encode_materials_view,
    expand_materials_view,
)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@pytest.fixture
def large_catalog():
    body = {"source_bundle": {"files": [
        {"path": "calculation.py", "text": 'quoted "fact"\n' * 14_000},
    ]}}
    raw = canonical(body)
    source = {"ref": "review-original:server_material:comparison_method",
              "hash": hashlib.sha256(raw.encode()).hexdigest()}
    return {
        "admission_ref": {"ref": "admission", "hash": "a" * 64},
        "task_binding_ref": {"ref": "task", "hash": "b" * 64},
        "review_originals": {
            "run_id": "run-regression", "request_hash": "c" * 64,
            "originals": [{"role": "comparison_method", "source_kind": "server_material",
                           "original_ref": source, "source_ref": source, "body_json": raw}],
        },
    }


def test_readable_catalog_recovers_exact_originals_within_unchanged_budget(large_catalog):
    original = copy.deepcopy(large_catalog)
    assert len(canonical(original).encode()) > 256_000
    displayed = encode_materials_view(large_catalog)
    assert len(canonical(displayed).encode()) <= 256_000
    assert large_catalog == original
    row = displayed["review_originals"]["originals"][0]
    assert row["body_json"] == json.loads(original["review_originals"]["originals"][0]["body_json"])
    assert row["source_ref"] == original["review_originals"]["originals"][0]["source_ref"]
    assert expand_materials_view(displayed, run_id="run-regression") == original
    assert expand_materials_view(original, run_id="run-regression") is original


@pytest.mark.parametrize("fault", ["body", "run", "index", "version", "duplicate"])
def test_display_rejects_changed_content_or_binding(large_catalog, fault):
    view = encode_materials_view(large_catalog)
    protocol = view["catalog_bodies_view"]
    if fault == "body":
        view["review_originals"]["originals"][0]["body_json"]["foreign"] = True
    elif fault == "run":
        protocol["run_id"] = "another-run"
    elif fault == "index":
        protocol["entries"][0]["catalog_index"] = 1
    elif fault == "version":
        protocol["schema_version"] = "unknown"
    else:
        protocol["entries"].append(copy.deepcopy(protocol["entries"][0]))
    with pytest.raises(ValueError, match="perpetual_materials_view_invalid"):
        expand_materials_view(view, run_id="run-regression")
