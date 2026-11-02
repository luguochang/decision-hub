from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from packages.kernel.decision_hub_kernel.application import positioning_runtime as runtime
from packages.kernel.decision_hub_kernel.application.perpetual_positioning_source import (
    _calculate,  # pyright: ignore[reportPrivateUsage] -- exact T5 calculation entry fixture
)
from packages.kernel.decision_hub_kernel.application.research_graph_resources import (
    read_graph_resource_refs,
)
from packages.kernel.decision_hub_kernel.ports.positioning_full import full_thresholds_sha256

NOW = datetime(2026, 11, 2, tzinfo=UTC)
FULL_RESOURCE = "packs/positioning/full-thresholds.yaml"
FULL_CONSUMER = "packages/kernel/decision_hub_kernel/ports/positioning_full.py"


def full_value() -> dict[str, Any]:
    return dict(schema_version="positioning-full-features.v2",
                feature_semantics="positioning-live-full.v2", as_of=NOW.isoformat(),
                values={"f3": None}, crowding={"long": None, "short": None},
                state="unknown", state_conditions=dict.fromkeys("ABCD", "unknown"),
                missing=["funding_okx_reference_incomplete"], funding=dict(
                    as_of=NOW.isoformat(), per_venue={"binance": {}, "okx": {}}),
                liquidation_confirmation=dict(truth="unknown", evidence=None, reasons=["cold"]),
                config_sha256=full_thresholds_sha256())


def row_value(tmp_path: Path) -> dict[str, Any]:
    full = full_value()
    proof = tmp_path / "full.json"
    proof.write_text(json.dumps({"live_observation": full, "risk_basis": dict(
        scope_id="positioning:BTCUSDT", data_as_of=full["as_of"], features=full["values"],
        long_crowding=full["crowding"]["long"], short_crowding=full["crowding"]["short"],
        state=full["state"], state_conditions=full["state_conditions"])}), encoding="utf-8")
    full = full | dict(input_ref=str(proof),
                       input_sha256=hashlib.sha256(proof.read_bytes()).hexdigest())
    return runtime._empty("BTCUSDT") | dict(  # pyright: ignore[reportPrivateUsage]
        as_of=NOW.isoformat(), features={"f3": 1.0},
        features_meta=dict(sample_count={"f3": 270}, missing=[]), metrics=[],
        input_sha256="b" * 64, live_observation=full,
        feature_semantics="binance-research-proxy.v1")


def test_runtime_overview_keeps_full_and_proxy_separate(tmp_path: Path) -> None:
    store = runtime.PositioningRuntimeStore(tmp_path)
    store.save([row_value(tmp_path)], as_of=NOW)
    result = store.overview("owner", as_of=NOW)
    assert result["schema_version"] == "positioning-overview.v2"
    value = result["instruments"][0]
    assert value["live_observation"]["values"]["f3"] is None
    assert value["feature_semantics"] == "binance-research-proxy.v1"
    assert value["state"] == "unknown"


def test_t5_retains_full_unknown_even_when_proxy_model_is_unavailable(tmp_path: Path) -> None:
    row = row_value(tmp_path)
    source = tmp_path / "snapshot.json"
    source.write_text(json.dumps(dict(schema_version="positioning-runtime.v2",
        as_of=NOW.isoformat(), instruments=[row])), encoding="utf-8")
    provenance = dict(snapshot=dict(path=str(source),
        sha256=hashlib.sha256(source.read_bytes()).hexdigest()))
    context = dict(symbol="BTCUSDT", cutoff=NOW.isoformat(), horizon="4h",
                   base_probabilities={"up": 0.4, "neutral": 0.2, "down": 0.4},
                   threshold_fraction="0.01")
    result = _calculate(context, provenance)
    assert result["schema_version"] == "perpetual-positioning-original.v2"
    assert result["probabilities"] == context["base_probabilities"]
    assert result["live_observation"] == row["live_observation"]
    assert result["status"] == "unavailable"


def test_declared_new_yaml_is_not_lost_from_captured_resource_closure() -> None:
    entries = (
        ("packages/kernel/decision_hub_kernel/application/perpetual_close_source.py",
         "docs/design/decision-product-control-2026-10-17/02_DECISION_METHOD_AND_EVALUATION.md"),
        ("packages/kernel/decision_hub_kernel/application/positioning_features.py",
         "packs/positioning/thresholds.v1.yaml"),
        (FULL_CONSUMER, FULL_RESOURCE),
    )
    payload = ("def graph_resource_inputs():\n    return " + repr(entries)).encode()
    assert read_graph_resource_refs(payload, [FULL_CONSUMER]) == (FULL_RESOURCE,)


def test_old_exact_resource_declaration_still_reads_without_new_resource() -> None:
    entry = ("packages/kernel/decision_hub_kernel/application/positioning_features.py",
             "packs/positioning/thresholds.v1.yaml")
    old_entries = (
        ("packages/kernel/decision_hub_kernel/application/perpetual_close_source.py",
         "docs/design/decision-product-control-2026-10-17/02_DECISION_METHOD_AND_EVALUATION.md"),
        entry,
    )
    payload = ("def graph_resource_inputs():\n    return " + repr(old_entries)).encode()
    assert read_graph_resource_refs(payload, [entry[0]]) == (entry[1],)


@pytest.mark.parametrize("damage", ["future_funding", "contradictory_risk"])
def test_full_source_rejects_future_or_internally_contradictory_proof(
    tmp_path: Path, damage: str,
) -> None:
    from packages.kernel.decision_hub_kernel.application.perpetual_positioning_full_source import (
        verify_live_observation,
    )

    value = row_value(tmp_path)["live_observation"]
    path = Path(value["input_ref"])
    proof = json.loads(path.read_bytes())
    if damage == "future_funding":
        value["funding"]["as_of"] = "2026-11-02T01:00:00+00:00"
        proof["live_observation"]["funding"]["as_of"] = value["funding"]["as_of"]
    else:
        proof["risk_basis"]["features"] = {"f3": 9999.0}
    path.write_text(json.dumps(proof), encoding="utf-8")
    value["input_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError):
        verify_live_observation(value, cutoff=NOW, symbol="BTCUSDT")


def test_v1_snapshot_cannot_smuggle_unverified_full_fields(tmp_path: Path) -> None:
    row = row_value(tmp_path)
    row["live_observation"] = {"as_of": NOW.isoformat()}
    source = tmp_path / "v1.json"
    source.write_text(json.dumps(dict(schema_version="positioning-runtime.v1",
        as_of=NOW.isoformat(), instruments=[row])), encoding="utf-8")
    context = dict(symbol="BTCUSDT", cutoff=NOW.isoformat(), horizon="4h",
                   base_probabilities={"up": .4, "neutral": .2, "down": .4},
                   threshold_fraction="0.01")
    result = _calculate(context, dict(snapshot=dict(path=str(source),
        sha256=hashlib.sha256(source.read_bytes()).hexdigest())))
    assert "live_observation" not in result
    assert result["schema_version"] == "perpetual-positioning-original.v1"


def test_actual_binder_output_is_accepted_by_t5_verifier(tmp_path: Path) -> None:
    from packages.kernel.decision_hub_kernel.application.perpetual_positioning_full_source import (
        verify_live_observation,
    )
    from packages.kernel.decision_hub_kernel.application.positioning_live_full import (
        bind_unavailable_result,
    )

    value = runtime._empty("BTCUSDT") | dict(as_of=NOW.isoformat())  # pyright: ignore[reportPrivateUsage]
    full = bind_unavailable_result(value, tmp_path)["live_observation"]
    assert full["as_of"].endswith("Z")
    verify_live_observation(full, cutoff=NOW, symbol="BTCUSDT")
