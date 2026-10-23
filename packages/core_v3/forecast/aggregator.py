"""三个独立会话按方向取中位数，显式保留未校准与视角分歧。"""

from collections.abc import Sequence

from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.aggregation_models import (
    ForecastAggregate,
    ForecastBaseRateSummary,
    aggregation_numbers,
)
from packages.core_v3.forecast.bindings import FORECAST_ROLES, forecast_materials, make_view_binding
from packages.core_v3.forecast.input_models import ForecastInputs, digest
from packages.core_v3.forecast.llm_models import ForecastView


def invalid(reason: str) -> CoreError:
    return CoreError(
        ErrorCode.STAGE_TRANSITION_INVALID, "三视角聚合输入未通过核验。", reason=reason
    )


def _views(
    inputs: ForecastInputs, views: Sequence[ForecastView]
) -> tuple[ForecastView, ForecastView, ForecastView]:
    if len(views) != 3:
        raise invalid("forecast_view_count_invalid")
    verified = [
        ForecastView.model_validate(view.model_dump(mode="python", warnings="error"))
        for view in views
    ]
    by_key = {view.view_key: view for view in verified}
    if set(by_key) != {key for key, _ in FORECAST_ROLES}:
        raise invalid("forecast_view_keys_invalid")
    ordered = tuple(by_key[key] for key, _ in FORECAST_ROLES)
    for view, (key, role) in zip(ordered, FORECAST_ROLES, strict=True):
        if view.role != role or view.input_sha256 != digest(make_view_binding(inputs, key, role)):
            raise invalid("forecast_view_binding_mismatch")
        if not set(view.evidence_source_ids) <= {item.source_id for item in inputs.evidence.items}:
            raise invalid("forecast_view_citation_unproven")
    return ordered[0], ordered[1], ordered[2]


def _base_rate(inputs: ForecastInputs) -> ForecastBaseRateSummary:
    base = inputs.base_rate
    return ForecastBaseRateSummary(
        probabilities=base.probabilities,
        counts=base.counts,
        matched_count=base.matched_count,
        current_regime=base.current_regime,
        return_abs_quantiles=base.return_abs_quantiles,
        window_start=base.window_start,
        observed_start=base.observed_start,
        observed_end=base.observed_end,
        latest_known_at=base.latest_known_at,
        manifest_sha256=base.manifest_sha256,
        config_sha256=base.config_sha256,
        result_sha256=digest(base.model_dump(mode="json")),
    )


def aggregate_views(inputs: ForecastInputs, views: Sequence[ForecastView]) -> ForecastAggregate:
    try:
        frozen = ForecastInputs.model_validate(inputs.model_dump(mode="python", warnings="error"))
        if frozen.input_manifest.get("base_rate_result_sha256") != digest(
            frozen.base_rate.model_dump(mode="json")
        ):
            raise invalid("forecast_base_rate_binding_mismatch")
        ordered = _views(frozen, views)
        numbers = aggregation_numbers(ordered)
        return ForecastAggregate(
            run_id=frozen.run_id,
            symbol=frozen.symbol,
            horizon=frozen.horizon,
            as_of=frozen.as_of,
            target_end=frozen.target_end,
            reference_price=frozen.reference_price,
            reference_at=frozen.reference_at,
            reference_known_at=frozen.reference_known_at,
            reference_source_id=frozen.reference_source_id,
            input_manifest=frozen.input_manifest,
            materials=forecast_materials(frozen),
            inputs_sha256=digest(frozen.input_manifest),
            views=ordered,
            base_rate=_base_rate(frozen),
            coordinate_medians=numbers.medians,
            median_mass=numbers.mass,
            probabilities=numbers.probabilities,
            disagreement=numbers.disagreement,
        )
    except (ValueError, TypeError, ValidationError) as error:
        raise invalid("forecast_aggregation_invalid") from error
