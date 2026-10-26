from __future__ import annotations

import hashlib

# ruff: noqa: E402 -- isolated physical D source with explicit Main dependencies.
import inspect
import json
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from historical_test_runtime import OUTPUT_ROOT, SOURCE_ROOT, normal_import, write_imports

ROOT = Path(__file__).resolve().parents[1]
MAIN = SOURCE_ROOT
PRODUCT = SOURCE_ROOT
IMPORTS = []

from packages.contracts_py.decision_hub_contracts import EvidenceCandidate
from packages.provider_adapters.historical.gate_daily import normalize_gate_daily_payload


def load(relative: str, name: str):
    path = PRODUCT / relative
    module = normal_import(name, relative)
    spec = module.__spec__
    assert spec is not None and spec.loader is not None
    assert Path(module.__file__).resolve() == path.resolve()
    IMPORTS.append(
        {"path": str(path.resolve()), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    )
    write_imports(IMPORTS)
    return module


MATERIAL = load(
    "packages/kernel/decision_hub_kernel/application/historical_review_material.py",
    "packages.kernel.decision_hub_kernel.application.historical_review_material",
)
CATALOG = load(
    "packages/kernel/decision_hub_kernel/application/perpetual_review_materials.py",
    "packages.kernel.decision_hub_kernel.application.perpetual_review_materials",
)


def dt(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def original_inputs() -> dict[str, Any]:
    original = json.loads((ROOT / "fixtures/public-daily-inputs.json").read_bytes())
    source = original["referenced_daily_return_original_fields"][0]["evidence"]
    receipt_json = original["referenced_daily_return_original_fields"][1]["original_attributes"][
        "daily_execution_receipt_json"
    ]
    receipt = json.loads(receipt_json)
    query = json.loads(receipt["adapter_query_json"])
    evidence = EvidenceCandidate(
        evidence_id=source["evidence_id"],
        requirement_id=query["requirement_id"],
        kind="market",
        authority="exchange",
        source_id=source["source_id"],
        source_url=cast(
            Any,
            "https://api.gateio.ws/api/v4/spot/candlesticks?currency_pair=ETH_USDT&interval=1d",
        ),
        published_at=None,
        observed_at=dt(source["observed_at"]),
        received_at=dt(source["received_at"]),
        content_hash=source["content_hash"],
        excerpt=source["excerpt"],
        structured_payload_ref=source["structured_payload_ref"],
        tool_call_id=query["request_id"],
        research_session_id=query["research_session_id"],
        round=query["round"],
        quality="accepted",
        freshness_status="unknown",
        conflict_group=None,
    )
    corpus = json.loads((ROOT / "fixtures/public-history-provenance.json").read_bytes())
    rows = corpus["rows"]
    for row in rows.values():
        for key in (
            "created_at",
            "updated_at",
            "finished_at",
            "window_start_at",
            "window_end_at",
            "started_at",
            "completed_at",
            "recorded_at",
        ):
            if row.get(key) is not None:
                row[key] = dt(row[key]).isoformat()
    normalized = normalize_gate_daily_payload(
        json.loads((ROOT / "fixtures/raw90.json").read_bytes()),
        start=dt(rows["data_jobs"]["window_start_at"]),
        end=dt(rows["data_jobs"]["window_end_at"]),
        closed_at=dt(rows["raw_captures"]["completed_at"]),
    )
    selected = [
        row
        for row in normalized
        if dt(query["window_start_at"]) <= dt(str(row["timestamp"])) < dt(query["window_end_at"])
    ]
    return dict(
        evidence=evidence,
        receipt_json=receipt_json,
        raw_body=(ROOT / "fixtures/raw90.json").read_bytes(),
        coverage_body=(ROOT / "fixtures/coverage.json").read_bytes(),
        source_job=rows["data_jobs"],
        source_capture=rows["raw_captures"],
        selected_rows=selected,
        partition_bodies={
            "historical-partition://sha256/" + path.stem: path.read_bytes()
            for path in (ROOT / "fixtures/partitions").glob("*.json")
        },
        as_of=dt("2026-10-26T11:18:20Z"),
    )


def material():
    values = original_inputs()
    values.pop("selected_rows")
    return MATERIAL.build_daily_review_material(**values)


def catalog(material: dict[str, Any] | None = None, *, inputs_only=False) -> Any:
    values = original_inputs()
    source_fixture = json.loads((ROOT / "fixtures/perpetual-preparation.json").read_bytes())
    options = source_fixture["options"]
    materials = {
        row["role"]: json.loads(row["body_json"])
        for row in options["review_originals"]["originals"]
        if row["source_kind"] == "server_material"
    }
    for row in options["review_originals"]["originals"]:
        if row["source_kind"] == "server_material":
            materials[row["role"] + "_ref"] = row["original_ref"]
    materials["context"] = options["binding"]["context"]
    materials["method_ref"] = options["binding"]["method_ref"]
    request = SimpleNamespace(
        run_id=json.loads(values["receipt_json"])["run_id"],
        input_evidence=(),
        model_dump=lambda **_kwargs: {"run_id": "synthetic-catalog-request"},
        output_schema_ref="decision_product_v2.schema.yaml#/$defs/research_decision_synthesis_v2",
    )
    kwargs = dict(as_of=values["as_of"], evidence=[values["evidence"]])
    if "historical_materials" in inspect.signature(CATALOG.build_review_originals).parameters:
        kwargs["historical_materials"] = (
            {values["evidence"].evidence_id: material} if material else {}
        )
    return (
        (request, materials, kwargs)
        if inputs_only
        else CATALOG.build_review_originals(request, materials, **kwargs)
    )


def test_real_daily_source_requires_a_readable_material_beyond_the_4000_character_summary():
    values = original_inputs()
    view = material()
    body = json.loads(catalog(view)["originals"][-1]["body_json"])
    assert "historical_originals_v1" in body, (
        "Actual raw90/selected60 are absent from the original catalog producer"
    )
    assert body["historical_originals_v1"]["raw_body_utf8"].encode("utf-8") == values["raw_body"]
    assert len(body["historical_originals_v1"]["selected_rows"]) == 60
    assert body["excerpt"] == values["evidence"].excerpt


def test_legacy_summary_body_stays_exact_when_no_historical_material_is_supplied():
    values = original_inputs()
    body = json.loads(catalog()["originals"][-1]["body_json"])
    assert body == values["evidence"].model_dump(mode="json")
    assert len(body["excerpt"]) <= 4000


def test_real_source90_and_selected60_windows_original_hash_and_receipt_clocks_remain_distinct():
    view = material()
    assert view["source_window"] == {
        "start_at": "2026-07-28T00:00:00+00:00",
        "end_at": "2026-10-26T00:00:00+00:00",
        "row_count": 90,
    }
    assert view["selection_window"] == {
        "start_at": "2026-08-27T00:00:00+00:00",
        "end_at": "2026-10-26T00:00:00+00:00",
        "row_count": 60,
    }
    assert (
        view["raw_body_sha256"]
        == "031e2302cabc8b9dadc1818a01c7c7d854c8e8d7408a93d6c4884a3568402862"
    )
    assert view["source_capture"]["recorded_at"] == "2026-10-26T02:27:27.575321+00:00"
    assert view["evidence_received_at"] == "2026-10-26T11:16:17.650095+00:00"
    assert view["selected_rows"][0]["timestamp"] == "2026-08-27T00:00:00+00:00"
    assert view["selected_rows"][-1]["timestamp"] == "2026-10-25T00:00:00+00:00"
    assert len(view["partition_originals"]) == 4
    assert len(json.dumps(view, ensure_ascii=False).encode()) < MATERIAL.MAX_MATERIAL_BYTES


@pytest.mark.parametrize(
    "change",
    [
        "raw_bytes",
        "coverage_bytes",
        "capture_clock",
        "selected_rows",
        "partition_missing",
        "partition_bytes",
        "receipt_code",
        "loaded_code",
    ],
)
def test_changed_or_incomplete_originals_cannot_be_promoted_to_the_readable_material(change):
    view = deepcopy(material())
    if change == "raw_bytes":
        view["raw_body_utf8"] += " "
    elif change == "coverage_bytes":
        view["coverage_manifest_utf8"] += " "
    elif change == "capture_clock":
        view["source_capture"]["recorded_at"] = "2026-10-26T11:18:21+00:00"
    elif change == "selected_rows":
        view["selected_rows"].pop()
    elif change == "partition_missing":
        view["partition_originals"].pop()
    elif change == "partition_bytes":
        view["partition_originals"][0]["utf8"] += " "
    elif change == "receipt_code":
        value = json.loads(view["execution_receipt_json"])
        value["normalized_rows_hash"] = "f" * 64
        view["execution_receipt_json"] = json.dumps(value, sort_keys=True, separators=(",", ":"))
    elif change == "loaded_code":
        value = json.loads(view["execution_receipt_json"])
        key = next(iter(value["loaded_identity"]["callable_code_hashes"]))
        value["loaded_identity"]["callable_code_hashes"][key] = "f" * 64
        view["execution_receipt_json"] = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
    with pytest.raises(ValueError):
        MATERIAL.validate_daily_review_material(
            view, original_inputs()["evidence"], as_of=dt("2026-10-26T11:18:20Z")
        )


def test_an_information_snapshot_before_the_real_parent_receipt_cannot_carry_the_material():
    values = original_inputs()
    values.pop("selected_rows")
    values["as_of"] = dt("2026-10-26T11:16:17Z")
    with pytest.raises(ValueError, match="time_mismatch"):
        MATERIAL.build_daily_review_material(**values)


def reader_scope(monkeypatch, projected):
    from packages.kernel.decision_hub_kernel.application import research_evidence

    values = original_inputs()
    monkeypatch.setattr(research_evidence, "_evidence_model", lambda _row: values["evidence"])
    monkeypatch.setattr(research_evidence, "_validate_acquisition_receipt", lambda *_args: None)
    monkeypatch.setattr(MATERIAL, "read_daily_review_material_in_session", projected)
    # No SQL is executed: the adjacent persisted/acquisition adapters are
    # controlled here; assertions exercise actual selection and hash readback.
    session = SimpleNamespace(
        scalars=lambda _query: SimpleNamespace(
            all=lambda: [SimpleNamespace(accepted_at=values["evidence"].received_at)]
        )
    )
    request, materials, _kwargs = catalog(inputs_only=True)
    return session, request, materials, values["as_of"]


def test_old_selected_body_is_not_upgraded_or_forced_to_read_new_originals(monkeypatch):
    old = catalog()

    def forbidden(*_args, **_kwargs):
        raise AssertionError("A legacy selected entry must not read or add a new material")

    session, request, materials, at = reader_scope(monkeypatch, forbidden)
    assert (
        CATALOG.read_review_originals_in_session(
            session, request, materials, as_of=at, selected=old
        )
        == old
    )


def test_new_selected_body_reconstructs_exactly_and_missing_originals_cannot_downgrade_it(
    monkeypatch,
):
    view = material()
    selected = catalog(view)
    session, request, materials, at = reader_scope(monkeypatch, lambda *_args, **_kwargs: view)
    assert (
        CATALOG.read_review_originals_in_session(
            session, request, materials, as_of=at, selected=selected
        )
        == selected
    )
    monkeypatch.setattr(
        MATERIAL, "read_daily_review_material_in_session", lambda *_args, **_kwargs: None
    )
    with pytest.raises(ValueError, match="changed_or_unavailable"):
        CATALOG.read_review_originals_in_session(
            session, request, materials, as_of=at, selected=selected
        )


def test_fresh_missing_originals_remains_the_legacy_summary_without_a_success_claim(monkeypatch):
    session, request, materials, at = reader_scope(monkeypatch, lambda *_args, **_kwargs: None)
    actual = CATALOG.read_review_originals_in_session(session, request, materials, as_of=at)
    assert actual == catalog()
    assert MATERIAL.KEY not in json.loads(actual["originals"][-1]["body_json"])


def test_readonly_content_lookup_creates_no_directories_and_rejects_path_references(tmp_path):
    missing = tmp_path / "missing-root"
    with pytest.raises(FileNotFoundError):
        MATERIAL._content(missing, "coverage-manifest://sha256/" + "a" * 64, MATERIAL._COVERAGE)
    assert not missing.exists()
    with pytest.raises(ValueError, match="ref_invalid"):
        MATERIAL._content(missing, "coverage-manifest://sha256/../../outside", MATERIAL._COVERAGE)
    assert not missing.exists()


def test_material_and_catalog_fit_existing_bounds_once_without_repeating_it_per_fact():
    value = catalog(material())
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert len(encoded) < 640_000
    assert (
        sum("historical_originals_v1" in json.loads(row["body_json"]) for row in value["originals"])
        == 1
    )
    (OUTPUT_ROOT / "projected-catalog.json").write_bytes(encoded)


def test_a_legitimate_multi_dataset_job_does_not_turn_its_partition_union_into_an_eth_rejection():
    values = original_inputs()
    values.pop("selected_rows")
    # A synthetic legitimate combined job around unchanged real ETH originals.
    # This is a compatibility fixture, not a modified live job or acceptance.
    job = values["source_job"]
    job["dataset_ids_json"] = '["crypto.eth_usdt.ohlcv_1d","crypto.btc_usdt.ohlcv_1d"]'
    job["partition_refs_json"] = json.dumps(
        json.loads(job["partition_refs_json"]) + ["historical-partition://sha256/" + "a" * 64]
    )
    request = {
        "dataset_ids": json.loads(job["dataset_ids_json"]),
        "requested_by": job["requested_by"],
        "window_start_at": job["window_start_at"],
        "window_end_at": job["window_end_at"],
    }
    job["request_hash"] = hashlib.sha256(
        json.dumps(request, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    receipt = json.loads(values["receipt_json"])
    receipt["job_request_hash"] = job["request_hash"]
    values["receipt_json"] = json.dumps(
        receipt,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    view = MATERIAL.build_daily_review_material(**values)
    assert view["dataset_id"] == "crypto.eth_usdt.ohlcv_1d"
    assert len(view["partition_originals"]) == 4
    assert all("a" * 64 not in part["ref"] for part in view["partition_originals"])


def test_fresh_multiple_history_views_skip_whole_excess_materials_within_the_existing_catalog_cap(
    monkeypatch,
):
    from packages.kernel.decision_hub_kernel.application import research_evidence

    # Synthetic catalog-capacity scope; this does not assert acquisition or
    # daily execution admission for these cloned identities.
    values = original_inputs()
    candidates = [
        values["evidence"].model_copy(update={"evidence_id": f"synthetic_capacity_{i}"})
        for i in range(10)
    ]
    views = {}
    for evidence in candidates:
        inputs = original_inputs()
        inputs.pop("selected_rows")
        inputs["evidence"] = evidence
        receipt = json.loads(inputs["receipt_json"])
        strategy = json.loads(receipt["strategy_receipt_json"])
        strategy["evidence_refs"] = [evidence.evidence_id]
        receipt["strategy_receipt_json"] = json.dumps(
            strategy, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        inputs["receipt_json"] = json.dumps(
            receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        views[evidence.evidence_id] = MATERIAL.build_daily_review_material(**inputs)
    monkeypatch.setattr(research_evidence, "_evidence_model", lambda row: row.evidence)
    monkeypatch.setattr(research_evidence, "_validate_acquisition_receipt", lambda *_args: None)
    monkeypatch.setattr(
        MATERIAL,
        "read_daily_review_material_in_session",
        lambda _session, *, evidence, **_kwargs: views[evidence.evidence_id],
    )
    session = SimpleNamespace(
        scalars=lambda _query: SimpleNamespace(
            all=lambda: [
                SimpleNamespace(accepted_at=evidence.received_at, evidence=evidence)
                for evidence in candidates
            ]
        )
    )
    request, materials, _kwargs = catalog(inputs_only=True)
    actual = CATALOG.read_review_originals_in_session(
        session, request, materials, as_of=values["as_of"]
    )
    raw = json.dumps(actual, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    assert len(raw) <= 640_000
    bodies = [
        json.loads(row["body_json"])
        for row in actual["originals"]
        if row["source_kind"] == "run_evidence"
    ]
    assert len(bodies) == 10
    assert 0 < sum(MATERIAL.KEY in body for body in bodies) < 10
    assert all(body["excerpt"] == values["evidence"].excerpt for body in bodies)


def test_v3_fresh_keeps_legacy_summary_before_optional_history_lookup(monkeypatch):
    from packages.kernel.decision_hub_kernel.ports.research_synthesis_protocol import (
        V3_DECISION_OUTPUT_SCHEMA_REF,
    )

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Event fresh scope must keep the original summary")

    session, request, materials, at = reader_scope(monkeypatch, forbidden)
    request.output_schema_ref = V3_DECISION_OUTPUT_SCHEMA_REF
    actual = CATALOG.read_review_originals_in_session(session, request, materials, as_of=at)
    assert actual == catalog()
