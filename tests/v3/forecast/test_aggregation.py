"""三视角概率使用手算期望，不调用模型或网络。"""

import json
from datetime import timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from typing import cast

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.aggregation_models import ForecastAggregate
from packages.core_v3.forecast.aggregator import aggregate_views
from packages.core_v3.forecast.bindings import FORECAST_ROLES
from packages.core_v3.forecast.input_models import ForecastInputs
from packages.core_v3.forecast.llm_adjuster import LlmAdjuster
from packages.core_v3.forecast.llm_models import ForecastView
from packages.core_v3.research.state_machine import JsonValue

from .test_llm_adjuster import ProofExecutor, output, setup


async def sample_views(db_path: Path) -> tuple[ForecastInputs, list[ForecastView]]:
    context, inputs = setup(db_path)
    values = ((0.8, 0.1, 0.1), (0.6, 0.2, 0.2), (0.2, 0.7, 0.1))
    views: list[ForecastView] = []
    for (key, role), (up, down, neutral) in zip(FORECAST_ROLES, values, strict=True):
        response: dict[str, JsonValue] = {
            **output(),
            "probabilities": {"up": up, "down": down, "neutral": neutral},
        }
        view = await LlmAdjuster(ProofExecutor(response)).estimate(
            context, inputs, view_key=key, role=role
        )
        views.append(
            view.model_copy(
                update={
                    "session_id": f"synthetic:session:{key}",
                    "request_id": f"synthetic:request:{key}",
                    "cassette_id": f"synthetic:cassette:{key}",
                }
            )
        )
    return inputs, views


async def test_coordinate_median_normalization_and_max_tv_are_hand_checked(db_path: Path) -> None:
    inputs, views = await sample_views(db_path)
    result = aggregate_views(inputs, views)
    assert result.coordinate_medians == {"up": 0.6, "down": 0.2, "neutral": 0.1}
    assert result.median_mass == 0.9
    assert result.probabilities == {"up": 0.666667, "down": 0.222222, "neutral": 0.111111}
    assert sum(Decimal(str(value)) for value in result.probabilities.values()) == Decimal(1)
    assert result.disagreement == 0.6
    assert result.disagreement_metric == "max_pairwise_total_variation"
    assert result.disagreement_formula == "max(sum(abs(p_i-p_j))/2)"
    assert result.market_anchor is None and result.calibrator is None and result.calibrated is False
    assert result.calibration_label == "研究估计，未校准"
    assert result.reference_price == inputs.reference_price
    assert result.base_rate.counts == inputs.base_rate.counts
    assert result.input_manifest == inputs.input_manifest
    assert aggregate_views(inputs, list(reversed(views))) == result
    assert ForecastAggregate.model_validate_json(result.model_dump_json()) == result
    assert '"samples"' not in result.model_dump_json()


@pytest.mark.parametrize(
    "kind",
    [
        "two",
        "four",
        "duplicate_key",
        "session",
        "request",
        "role",
        "input_sha",
        "foreign_run",
        "asof",
        "reference",
        "base_rate",
        "citation",
    ],
)
async def test_incomplete_or_cross_input_views_cannot_be_aggregated(
    db_path: Path, kind: str
) -> None:
    inputs, views = await sample_views(db_path)
    if kind == "two":
        views = views[:2]
    elif kind == "four":
        views.append(views[0])
    else:
        updates: dict[str, object] = {
            "duplicate_key": {"view_key": views[0].view_key},
            "session": {"session_id": views[0].session_id},
            "request": {"request_id": views[0].request_id},
            "role": {"role": "其他角色"},
            "input_sha": {"input_sha256": "a" * 64},
            "foreign_run": {"run_id": "other"},
            "asof": {"as_of": inputs.as_of + timedelta(seconds=1)},
            "reference": {"reference_price": "1.000"},
            "base_rate": {
                "base_rate_probabilities": {"up": 1.0, "down": 0.0, "neutral": 0.0},
                "base_rate_deltas": {"up": -0.4, "down": 0.2, "neutral": 0.2},
            },
            "citation": {"evidence_source_ids": ("invented",)},
        }
        views[1] = views[1].model_copy(update=cast(dict[str, object], updates[kind]))
    with pytest.raises(CoreError):
        aggregate_views(inputs, views)


async def test_zero_median_mass_fails_instead_of_fabricating_uniform_distribution(
    db_path: Path,
) -> None:
    inputs, views = await sample_views(db_path)
    for index, view in enumerate(views):
        probabilities = {
            "up": float(index == 0),
            "down": float(index == 1),
            "neutral": float(index == 2),
        }
        deltas = {
            "up": probabilities["up"],
            "down": probabilities["down"],
            "neutral": probabilities["neutral"] - 1,
        }
        views[index] = view.model_copy(
            update={"probabilities": probabilities, "base_rate_deltas": deltas}
        )
    with pytest.raises(CoreError) as caught:
        aggregate_views(inputs, views)
    assert caught.value.code is ErrorCode.PROBABILITY_SUM_INVALID
    assert caught.value.context["reason"] == "zero_median_mass"


async def test_max_tv_one_and_identical_zero_are_not_averaged_away(db_path: Path) -> None:
    inputs, views = await sample_views(db_path)
    for index, vector in enumerate(((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.5, 0.5, 0.0))):
        up, down, neutral = vector
        views[index] = views[index].model_copy(
            update={
                "probabilities": {"up": up, "down": down, "neutral": neutral},
                "base_rate_deltas": {"up": up, "down": down, "neutral": neutral - 1},
            }
        )
    assert aggregate_views(inputs, views).disagreement == 1.0
    for index in range(1, 3):
        views[index] = views[index].model_copy(
            update={
                "probabilities": views[0].probabilities,
                "base_rate_deltas": views[0].base_rate_deltas,
            }
        )
    assert aggregate_views(inputs, views).disagreement == 0.0


async def test_aggregation_and_model_validation_ignore_ambient_decimal_precision(
    db_path: Path,
) -> None:
    inputs, views = await sample_views(db_path)
    expected = aggregate_views(inputs, views)
    with localcontext() as context:
        context.prec = 2
        actual = aggregate_views(inputs, views)
        restored = ForecastAggregate.model_validate_json(actual.model_dump_json())
    assert actual == restored == expected
    tampered = expected.model_dump(mode="json")
    tampered["disagreement"] = 0.1
    with pytest.raises((ValidationError, CoreError)):
        ForecastAggregate.model_validate_json(json.dumps(tampered))


async def test_serialized_aggregate_rechecks_each_actual_role_binding(db_path: Path) -> None:
    inputs, views = await sample_views(db_path)
    aggregate = aggregate_views(inputs, views)
    tampered = json.loads(aggregate.model_dump_json())
    tampered["views"][0]["input_sha256"] = "b" * 64
    with pytest.raises((ValidationError, CoreError)):
        ForecastAggregate.model_validate_json(json.dumps(tampered))


@pytest.mark.parametrize("kind", ["result_sha", "manifest_sha", "config_sha", "citation"])
async def test_serialized_compact_provenance_cannot_detach_from_binding(
    db_path: Path, kind: str
) -> None:
    inputs, views = await sample_views(db_path)
    value = json.loads(aggregate_views(inputs, views).model_dump_json())
    if kind == "citation":
        value["views"][0]["evidence_source_ids"] = ["invented"]
    else:
        value["base_rate"][kind + "256"] = "a" * 64
    with pytest.raises((ValidationError, CoreError)):
        ForecastAggregate.model_validate_json(json.dumps(value))


async def test_median_mass_above_one_is_explicitly_normalized(db_path: Path) -> None:
    inputs, views = await sample_views(db_path)
    for index, (up, down, neutral) in enumerate(
        ((0.5, 0.5, 0.0), (0.5, 0.0, 0.5), (0.0, 0.5, 0.5))
    ):
        views[index] = views[index].model_copy(
            update={
                "probabilities": {"up": up, "down": down, "neutral": neutral},
                "base_rate_deltas": {"up": up, "down": down, "neutral": neutral - 1},
            }
        )
    result = aggregate_views(inputs, views)
    assert result.median_mass == 1.5
    assert result.probabilities == {"up": 0.333334, "down": 0.333333, "neutral": 0.333333}
    assert result.disagreement == 0.5


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": True},
        {"schema_version": 2},
        {"calibrated": 0},
        {"market_anchor": {}},
        {"as_of": "2026-01-01T00:05:00"},
    ],
)
async def test_serialized_fixed_tags_and_aware_time_are_strict(
    db_path: Path, changes: dict[str, object]
) -> None:
    inputs, views = await sample_views(db_path)
    raw = json.loads(aggregate_views(inputs, views).model_dump_json())
    raw.update(changes)
    with pytest.raises((ValidationError, CoreError)):
        ForecastAggregate.model_validate_json(json.dumps(raw))


@pytest.mark.parametrize(
    "field,change",
    [
        ("observed_end", "future"),
        ("observed_start", "future"),
        ("window_start", "future"),
        ("latest_known_at", "before_observed_end"),
    ],
)
async def test_serialized_historical_coverage_cannot_cross_actual_time_boundary(
    db_path: Path,
    field: str,
    change: str,
) -> None:
    inputs, views = await sample_views(db_path)
    aggregate = aggregate_views(inputs, views)
    value = json.loads(aggregate.model_dump_json())
    instant = (
        inputs.as_of + timedelta(days=1)
        if change == "future"
        else aggregate.base_rate.observed_end - timedelta(seconds=1)
    )
    value["base_rate"][field] = instant.isoformat()
    with pytest.raises((ValidationError, CoreError)):
        ForecastAggregate.model_validate_json(json.dumps(value))


async def test_warmup_start_may_precede_window_and_partial_coverage_may_follow_it(
    db_path: Path,
) -> None:
    inputs, views = await sample_views(db_path)
    aggregate = aggregate_views(inputs, views)
    assert aggregate.base_rate.observed_start > aggregate.base_rate.window_start
    raw = json.loads(aggregate.model_dump_json())
    raw["base_rate"]["observed_start"] = (
        aggregate.base_rate.window_start - timedelta(hours=25)
    ).isoformat()
    assert (
        ForecastAggregate.model_validate_json(json.dumps(raw)).base_rate.observed_start
        < aggregate.base_rate.window_start
    )
