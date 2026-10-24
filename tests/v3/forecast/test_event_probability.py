"""联合情景不能从相关边际相乘，纯数学不得产生方向许可。"""

from decimal import Decimal, localcontext

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.event_probability import build_event_forecast
from packages.core_v3.forecast.event_probability_models import (
    EventForecast,
    EventProbabilityView,
    ProbabilityTriple,
    ScenarioPartition,
)
from tests.v3.forecast.test_event_support import definition, partition, view, views


def test_exact_joint_conservation_and_all_views_retained() -> None:
    result = build_event_forecast(partition(), views())
    assert result.selected_role == "macro"
    assert result.views == views() and result.scenarios == view().scenarios
    assert result.probabilities.model_dump() == {
        "up": "0.360000000000",
        "down": "0.290000000000",
        "neutral": "0.350000000000",
    }
    assert result.display_probabilities.model_dump() == {
        "up": "0.360000",
        "down": "0.290000",
        "neutral": "0.350000",
    }
    assert result.joint[0].up == "0.060000000000"
    assert result.shared_source_ids == ("synthetic:shared-source",)
    assert result.view_independence == "not_established"
    assert result.native_proof_status == "unverified" and result.calibrated is False


@pytest.mark.parametrize("bad", [True, 0.3, "NaN", "Infinity", "-0.100000", "1.100000", "0.3"])
def test_probability_strings_are_finite_exact_six_digits(bad: object) -> None:
    with pytest.raises(ValueError):
        ProbabilityTriple.model_validate({"up": bad, "down": "0.200000", "neutral": "0.500000"})


def test_bad_mass_and_boolean_calibration_are_not_normalized() -> None:
    with pytest.raises(ValueError):
        ProbabilityTriple(up="0.300000", down="0.200000", neutral="0.400000")
    with pytest.raises(ValueError):
        EventProbabilityView.model_validate({**view().model_dump(mode="python"), "calibrated": 0})
    changed = view().scenarios[0].model_copy(update={"p": "0.400000"})
    bad = view().model_copy(update={"scenarios": (changed, *view().scenarios[1:])})
    with pytest.raises(CoreError):
        build_event_forecast(partition(), (bad, views()[1], views()[2]))


@pytest.mark.parametrize("damage", ["hole", "overlap", "duplicate_metric", "wrong_width"])
def test_joint_partition_has_exactly_one_owner_for_every_atom(damage: str) -> None:
    raw = partition().model_dump(mode="python")
    if damage == "hole":
        raw["scenarios"] = partition().scenarios[:-1]
    elif damage == "overlap":
        raw["scenarios"] = (
            *partition().scenarios,
            definition("extra", (("above_consensus",) * 2,)),
        )
    elif damage == "duplicate_metric":
        raw["metric_ids"] = ("cpi", "cpi")
    else:
        raw["scenarios"] = (definition("bad", (("above_consensus",),)),)
    with pytest.raises(ValueError):
        ScenarioPartition.model_validate(raw)


def test_correlated_joint_has_no_manufactured_mixed_mass() -> None:
    fixture = view()
    rows = tuple(
        row.model_copy(update={"p": p})
        for row, p in zip(fixture.scenarios, ("0.500000", "0.500000", "0.000000"), strict=True)
    )
    models = tuple(model.model_copy(update={"scenarios": rows}) for model in views())
    result = build_event_forecast(partition(), models)
    assert result.scenarios[-1].p == "0.000000"
    assert (
        result.joint[-1].up == result.joint[-1].down == result.joint[-1].neutral == "0.000000000000"
    )
    assert (
        sum(Decimal(getattr(row, key)) for row in result.joint for key in ("up", "down", "neutral"))
        == 1
    )


def test_joint_medoid_selects_real_middle_view_and_role_ties_are_fixed() -> None:
    middle = view("flow")
    low = view("macro").model_copy(
        update={
            "scenarios": tuple(
                row.model_copy(
                    update={
                        "q": ProbabilityTriple(up="0.000000", down="1.000000", neutral="0.000000")
                    }
                )
                for row in middle.scenarios
            )
        }
    )
    high = view("skeptic").model_copy(
        update={
            "scenarios": tuple(
                row.model_copy(
                    update={
                        "q": ProbabilityTriple(up="1.000000", down="0.000000", neutral="0.000000")
                    }
                )
                for row in middle.scenarios
            )
        }
    )
    result = build_event_forecast(partition(), (low, middle, high))
    assert result.selected_role == "flow" and result.scenarios == middle.scenarios
    assert build_event_forecast(partition(), tuple(reversed(views()))).selected_role == "macro"
    with pytest.raises(CoreError):
        build_event_forecast(partition(), (low, middle, middle))


@pytest.mark.parametrize("damage", ["joint", "probabilities", "selected_role", "nested_nan"])
def test_serialized_and_shallow_frozen_derived_values_are_recomputed(damage: str) -> None:
    result = build_event_forecast(partition(), views())
    raw = result.model_dump(mode="python")
    if damage == "joint":
        raw["joint"] = (
            result.joint[0].model_copy(update={"up": "0.900000000000"}),
            *result.joint[1:],
        )
    elif damage == "probabilities":
        raw["probabilities"] = result.probabilities.model_copy(update={"up": "0.000000000000"})
    elif damage == "selected_role":
        raw["selected_role"] = "skeptic"
    else:
        altered = view().scenarios[0].q.model_copy(update={"up": float("nan")})
        bad_row = view().scenarios[0].model_copy(update={"q": altered})
        bad = view().model_copy(update={"scenarios": (bad_row, *view().scenarios[1:])})
        with pytest.raises(CoreError):
            build_event_forecast(partition(), (bad, views()[1], views()[2]))
        return
    with pytest.raises(ValueError):
        EventForecast.model_validate(raw)


def test_probability_arithmetic_ignores_ambient_decimal_precision() -> None:
    expected = build_event_forecast(partition(), views())
    with localcontext() as active:
        active.prec = 2
        assert build_event_forecast(partition(), views()) == expected


def test_display_rounding_has_fixed_ties_and_never_overwrites_joint_mass() -> None:
    p = ("0.333333", "0.333333", "0.333334")
    q = (
        ProbabilityTriple(up="1.000000", down="0.000000", neutral="0.000000"),
        ProbabilityTriple(up="0.000000", down="1.000000", neutral="0.000000"),
        ProbabilityTriple(up="0.000001", down="0.000001", neutral="0.999998"),
    )
    rows = tuple(
        row.model_copy(update={"p": mass, "q": conditional})
        for row, mass, conditional in zip(view().scenarios, p, q, strict=True)
    )
    result = build_event_forecast(
        partition(), tuple(v.model_copy(update={"scenarios": rows}) for v in views())
    )
    assert result.probabilities.up == result.probabilities.down == "0.333333333334"
    assert result.display_probabilities.up == "0.333334"
    assert result.display_probabilities.down == result.display_probabilities.neutral == "0.333333"
    assert result.scenarios == rows


def test_claimed_native_verification_and_unknown_scenario_identity_are_rejected() -> None:
    with pytest.raises(ValueError):
        EventProbabilityView.model_validate(
            {**view().model_dump(mode="python"), "native_proof_status": "verified"}
        )
    wrong = view().scenarios[0].model_copy(update={"scenario_id": "foreign"})
    broken = view().model_copy(update={"scenarios": (wrong, *view().scenarios[1:])})
    with pytest.raises(CoreError):
        build_event_forecast(partition(), (broken, views()[1], views()[2]))


def test_blank_source_identity_is_not_a_source_declaration() -> None:
    with pytest.raises(ValueError):
        EventProbabilityView.model_validate(
            {**view().model_dump(mode="python"), "source_ids": (" ",)}
        )
