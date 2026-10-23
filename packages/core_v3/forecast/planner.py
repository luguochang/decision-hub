"""确定性生成理论方案；缺成本不降级为零，坏输入不触发任何外部操作。"""

from decimal import DecimalException

from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.aggregation_models import ForecastAggregate
from packages.core_v3.forecast.aggregator import aggregate_views
from packages.core_v3.forecast.input_models import ForecastInputs, digest
from packages.core_v3.forecast.plan_activation import build_activation
from packages.core_v3.forecast.plan_cost_models import PlanCostInputs
from packages.core_v3.forecast.plan_math import invalid
from packages.core_v3.forecast.plan_models import (
    PlanBundle,
    funding_projection,
    select_side,
    side_plan,
)
from packages.core_v3.forecast.plan_policy import PlanVersion, plan_geometry_label, plan_labels


def _known_costs(value: object) -> PlanCostInputs:
    if value is None:
        raise CoreError(
            ErrorCode.FEATURE_NOT_FOUND,
            "成本输入缺失，不能以零成本替代。",
            reason="plan_cost_inputs_missing",
        )
    if not isinstance(value, PlanCostInputs):
        raise invalid("plan_cost_inputs_invalid")
    return PlanCostInputs.model_validate(value.model_dump(mode="python", warnings="error"))


def _known_forecast(inputs: ForecastInputs, value: ForecastAggregate) -> ForecastAggregate:
    verified = ForecastAggregate.model_validate(value.model_dump(mode="python", warnings="error"))
    if verified != aggregate_views(inputs, verified.views):
        raise invalid("plan_forecast_binding_mismatch")
    return verified


def build_plan(
    inputs: ForecastInputs,
    aggregate: ForecastAggregate,
    costs: PlanCostInputs,
    *,
    schema_version: PlanVersion = 1,
) -> PlanBundle:
    try:
        frozen = ForecastInputs.model_validate(inputs.model_dump(mode="python", warnings="error"))
        verified = _known_forecast(frozen, aggregate)
        known_costs = _known_costs(costs)
        funding = funding_projection(known_costs)
        long, short = (
            side_plan(verified, known_costs, funding, side) for side in ("long", "short")
        )
        selected, reasons, release = select_side(
            verified, long, short, schema_version=schema_version
        )
        price_status, scenario_clock = plan_labels(schema_version)
        return PlanBundle(
            schema_version=schema_version,
            run_id=frozen.run_id,
            symbol=frozen.symbol,
            horizon=frozen.horizon,
            as_of=frozen.as_of,
            target_end=frozen.target_end,
            reference_price=frozen.reference_price,
            reference_at=frozen.reference_at,
            reference_known_at=frozen.reference_known_at,
            reference_source_id=frozen.reference_source_id,
            inputs_sha256=digest(frozen.input_manifest),
            forecast_sha256=digest(verified.model_dump(mode="json")),
            cost_inputs_sha256=known_costs.manifest_sha256,
            forecast=verified,
            costs=known_costs,
            long=long,
            short=short,
            funding=funding,
            selected_side=selected,
            watch_reasons=reasons,
            release_conditions=release,
            price_status=price_status,
            scenario_clock=scenario_clock,
            geometry_label=plan_geometry_label(frozen.horizon),
            activation=build_activation(verified, known_costs, long, short, selected)
            if schema_version == 4
            else None,
        )
    except (
        ValidationError,
        ValueError,
        TypeError,
        KeyError,
        DecimalException,
        OverflowError,
    ) as error:
        raise invalid("plan_inputs_invalid") from error
