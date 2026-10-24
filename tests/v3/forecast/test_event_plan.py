"""完整数值和来源声明都不能代替真实审核、成本及执行许可。"""

from datetime import timedelta

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.causal_graph import evaluate_causal_graph
from packages.core_v3.forecast.event_family import build_event_target, load_cpi_pack
from packages.core_v3.forecast.event_plan import build_event_plan
from packages.core_v3.forecast.event_plan_models import EventPlan
from packages.core_v3.forecast.event_probability import build_event_forecast
from packages.core_v3.forecast.event_probability_models import ProbabilityTriple
from tests.v3.forecast.test_event_support import NOW, partition, views


def plan() -> EventPlan:
    return build_event_plan(
        build_event_forecast(partition(), views()),
        evaluate_causal_graph(load_cpi_pack().template, (), (), cutoff=NOW),
        build_event_target(
            symbol="BTC-USDT-PERP",
            horizon="24h",
            scheduled_at=NOW + timedelta(days=2),
            pre_cutoff=NOW,
        ),
    )


def test_all_event_candidates_remain_research_only_unactivated_and_unknown() -> None:
    result = plan()
    assert result.state == "hold" and result.execution_authorized is False
    assert result.probability_target_status == "unverified"
    assert len(result.candidates) == 3
    for candidate in result.candidates:
        assert candidate.status == "research_only" and candidate.state == "unactivated"
        assert candidate.selected_side == "watch" and candidate.execution_authorized is False
        assert (
            candidate.entry_price is None
            and candidate.stop_price is None
            and candidate.take_profit is None
        )
        assert candidate.fee_rate is None and candidate.funding_rate is None
        assert "native_forecast_proof_unverified" in candidate.continue_watch
        assert "explicit_paper_confirmation" in candidate.release_requirements
    assert result.candidates[0].directional_leader == "down"
    assert result.candidates[1].directional_leader == "neutral"
    assert result.candidates[2].directional_leader == "up"


def test_above_consensus_has_no_automatic_long_or_short_mapping() -> None:
    fixture = views()
    rows = (
        fixture[0]
        .scenarios[0]
        .model_copy(
            update={"q": ProbabilityTriple(up="0.800000", down="0.100000", neutral="0.100000")}
        ),
        *fixture[0].scenarios[1:],
    )
    up_forecast = build_event_forecast(
        partition(), tuple(view.model_copy(update={"scenarios": rows}) for view in fixture)
    )
    original = plan()
    changed = build_event_plan(up_forecast, original.causal, original.target)
    assert changed.candidates[0].directional_leader == "up"
    assert changed.candidates[0].selected_side == original.candidates[0].selected_side == "watch"
    assert changed.source_binding.forecast_sha256 != original.source_binding.forecast_sha256


@pytest.mark.parametrize(
    "damage", ["permission", "zero_bool", "candidate_side", "source_sha", "price"]
)
def test_serialized_candidate_and_source_binding_tampering_is_rejected(damage: str) -> None:
    original = plan()
    raw = original.model_dump(mode="python")
    if damage == "permission":
        raw["execution_authorized"] = True
    elif damage == "zero_bool":
        raw["execution_authorized"] = 0
    elif damage == "candidate_side":
        raw["candidates"] = (
            original.candidates[0].model_copy(update={"selected_side": "long"}),
            *original.candidates[1:],
        )
    elif damage == "source_sha":
        raw["source_binding"] = original.source_binding.model_copy(
            update={"forecast_sha256": "0" * 64}
        )
    else:
        raw["candidates"] = (
            original.candidates[0].model_copy(update={"entry_price": "100"}),
            *original.candidates[1:],
        )
    with pytest.raises(ValueError):
        EventPlan.model_validate(raw)


def test_post_actual_observations_and_bad_nested_values_cannot_fill_a_preplan() -> None:
    original = plan()
    later = evaluate_causal_graph(
        original.causal.template, (), (), cutoff=NOW + timedelta(seconds=1)
    )
    with pytest.raises(CoreError):
        build_event_plan(original.forecast, later, original.target)
    for changed in (
        original.forecast.model_copy(update={"calibrated": True}),
        original.forecast.model_copy(
            update={
                "probabilities": original.forecast.probabilities.model_copy(
                    update={"up": float("nan")}
                )
            }
        ),
    ):
        with pytest.raises(CoreError):
            build_event_plan(changed, original.causal, original.target)


def test_zero_prior_is_kept_without_automatic_release() -> None:
    original = plan()
    rows = tuple(
        row.model_copy(update={"p": p})
        for row, p in zip(
            original.forecast.scenarios, ("0.500000", "0.500000", "0.000000"), strict=True
        )
    )
    changed = build_event_plan(
        build_event_forecast(
            partition(), tuple(view.model_copy(update={"scenarios": rows}) for view in views())
        ),
        original.causal,
        original.target,
    )
    assert changed.candidates[-1].p == "0.000000"
    assert "zero_prior_scenario" in changed.candidates[-1].continue_watch


def test_caller_mutation_does_not_change_returned_plan_sources() -> None:
    from tests.v3.forecast.test_causal_graph import observation, policy

    declared = evaluate_causal_graph(
        load_cpi_pack().template,
        (observation("baseline"), observation("after")),
        (policy(),),
        cutoff=NOW + timedelta(seconds=40),
    )
    target = build_event_target(
        symbol="BTC-USDT-PERP",
        horizon="4h",
        scheduled_at=NOW + timedelta(days=2),
        pre_cutoff=declared.cutoff,
    )
    result = build_event_plan(build_event_forecast(partition(), views()), declared, target)
    saved = result.model_dump(mode="json")
    declared.observations[0].values["rate"] = "9.0"
    assert result.model_dump(mode="json") == saved
