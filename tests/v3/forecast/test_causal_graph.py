"""同向观察不是因果识别，纯来源声明没有验证原件的权限。"""

from datetime import timedelta
from decimal import localcontext

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.causal_graph import evaluate_causal_graph
from packages.core_v3.forecast.causal_graph_models import (
    CausalAssessment,
    CausalObservation,
    EvidenceReference,
    NodeObservationPolicy,
)
from packages.core_v3.forecast.event_family import load_cpi_pack
from tests.v3.forecast.test_event_support import NOW


def policy() -> NodeObservationPolicy:
    return NodeObservationPolicy(
        node_id="policy_expectations",
        unit="percent",
        source_ids=("synthetic:policy",),
        known_at=NOW - timedelta(days=1),
        baseline_start=NOW,
        baseline_end=NOW + timedelta(seconds=10),
        after_start=NOW + timedelta(seconds=20),
        after_end=NOW + timedelta(seconds=30),
        freshness_seconds=60,
    )


def observation(role: str) -> CausalObservation:
    seconds = 5 if role == "baseline" else 25
    known = NOW + timedelta(seconds=11 if role == "baseline" else 31)
    return CausalObservation.model_validate(
        {
            "node_id": "policy_expectations",
            "role": role,
            "unit": "percent",
            "values": {"rate": "4.000000" if role == "baseline" else "4.125000"},
            "event_time": NOW + timedelta(seconds=seconds),
            "known_at": known,
            "coverage_start": NOW if role == "baseline" else NOW + timedelta(seconds=20),
            "coverage_end": NOW + timedelta(seconds=10 if role == "baseline" else 30),
            "reference": EvidenceReference(
                observation_id=("a" if role == "baseline" else "b") * 64,
                content_sha256="c" * 64,
                source_id="synthetic:policy",
                known_at=known,
                source_kind="synthetic",
            ),
        }
    )


def test_missing_sources_are_unknown_not_zero_or_supported_edges() -> None:
    result = evaluate_causal_graph(load_cpi_pack().template, (), (), cutoff=NOW)
    assert len(result.nodes) == 5 and all(
        node.status == "unknown" and node.differences is None for node in result.nodes
    )
    assert result.state == "hold" and result.causal_established is False
    assert all(edge.state == "unknown" and edge.coefficient is None for edge in result.edges)


def test_complete_declared_measurements_only_produce_unverified_association() -> None:
    result = evaluate_causal_graph(
        load_cpi_pack().template,
        (observation("baseline"), observation("after")),
        (policy(),),
        cutoff=NOW + timedelta(seconds=40),
    )
    node = next(node for node in result.nodes if node.node_id == "policy_expectations")
    assert node.differences == {"rate": "0.125"}
    assert node.status == "observed_unverified" and result.state == "hold"
    assert all(edge.state == "unknown" for edge in result.edges)
    with localcontext() as active:
        active.prec = 2
        assert (
            evaluate_causal_graph(
                load_cpi_pack().template,
                (observation("baseline"), observation("after")),
                (policy(),),
                cutoff=NOW + timedelta(seconds=40),
            )
            == result
        )


@pytest.mark.parametrize("damage", ["unit", "coverage", "freshness", "source", "fields"])
def test_wrong_measurement_identity_or_window_cannot_make_a_verified_node(damage: str) -> None:
    after = observation("after")
    changes: dict[str, object] = {
        "unit": "basis_points" if damage == "unit" else after.unit,
        "coverage_start": NOW + timedelta(seconds=24)
        if damage == "coverage"
        else after.coverage_start,
        "event_time": NOW + timedelta(seconds=21) if damage == "freshness" else after.event_time,
        "values": {"foreign": "4.125"} if damage == "fields" else after.values,
    }
    if damage == "source":
        changes["reference"] = after.reference.model_copy(update={"source_id": "foreign"})
    selected_policy = (
        policy().model_copy(update={"freshness_seconds": 1}) if damage == "freshness" else policy()
    )
    result = evaluate_causal_graph(
        load_cpi_pack().template,
        (observation("baseline"), after.model_copy(update=changes)),
        (selected_policy,),
        cutoff=NOW + timedelta(seconds=40),
    )
    node = next(node for node in result.nodes if node.node_id == "policy_expectations")
    assert node.status == "unknown" and node.differences is None


def test_future_or_equal_known_and_shallow_nonfinite_are_rejected() -> None:
    for changed in (
        observation("after").model_copy(update={"known_at": NOW + timedelta(seconds=40)}),
        observation("after").model_copy(update={"values": {"rate": float("nan")}}),
    ):
        with pytest.raises(CoreError):
            evaluate_causal_graph(
                load_cpi_pack().template,
                (observation("baseline"), changed),
                (policy(),),
                cutoff=NOW + timedelta(seconds=40),
            )


def test_cycle_and_serialized_derived_observation_tampering_are_rejected() -> None:
    template = load_cpi_pack().template
    back = template.edges[-1].model_copy(
        update={"source": "crypto_response", "target": "inflation_surprise"}
    )
    with pytest.raises(ValueError):
        type(template).model_validate(
            {**template.model_dump(mode="python"), "edges": (*template.edges, back)}
        )
    result = evaluate_causal_graph(template, (), (), cutoff=NOW)
    with pytest.raises(ValueError):
        CausalAssessment.model_validate(
            {**result.model_dump(mode="python"), "causal_established": True}
        )
    with pytest.raises(ValueError):
        CausalAssessment.model_validate(
            {
                **result.model_dump(mode="python"),
                "nodes": tuple(
                    node.model_copy(update={"differences": {"fake": "0"}}) for node in result.nodes
                ),
            }
        )


def test_negative_crypto_quote_is_unknown_instead_of_a_computed_price_change() -> None:
    declared = tuple(
        item.model_copy(
            update={
                "node_id": "crypto_response",
                "unit": "USDT_per_base_asset",
                "values": {"close": "100" if item.role == "baseline" else "-100"},
            }
        )
        for item in (observation("baseline"), observation("after"))
    )
    configured = policy().model_copy(
        update={"node_id": "crypto_response", "unit": "USDT_per_base_asset"}
    )
    result = evaluate_causal_graph(
        load_cpi_pack().template, declared, (configured,), cutoff=NOW + timedelta(seconds=40)
    )
    node = next(node for node in result.nodes if node.node_id == "crypto_response")
    assert node.status == "unknown" and node.differences is None


def test_blank_evidence_source_identity_is_not_a_valid_reference() -> None:
    with pytest.raises(ValueError):
        EvidenceReference.model_validate(
            {**observation("baseline").reference.model_dump(mode="python"), "source_id": " "}
        )


def test_caller_mutation_does_not_change_returned_observation_originals() -> None:
    after = observation("after")
    result = evaluate_causal_graph(
        load_cpi_pack().template,
        (observation("baseline"), after),
        (policy(),),
        cutoff=NOW + timedelta(seconds=40),
    )
    saved = result.model_dump(mode="json")
    after.values["rate"] = "9.0"
    assert result.model_dump(mode="json") == saved
