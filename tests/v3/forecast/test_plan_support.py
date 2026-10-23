"""纯方案测试使用明确合成的分位数；真实原件核验由 plan_inputs 测试负责。"""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from packages.core_v3.feature_store.funding_adapter import funding_source_id
from packages.core_v3.forecast.aggregation_models import ForecastAggregate
from packages.core_v3.forecast.aggregator import aggregate_views
from packages.core_v3.forecast.bindings import make_view_binding
from packages.core_v3.forecast.input_models import ForecastInputs, digest
from packages.core_v3.forecast.plan_cost_models import (
    FundingQuote,
    PlanCostInputs,
    initial_paper_cost_policy,
)
from packages.core_v3.research.state_machine import JsonValue

from .test_aggregation import sample_views


async def plan_case(
    db_path: Path,
    *,
    stop_ratio: str = "0.02",
    target_ratio: str = "0.05",
    vector: tuple[float, float, float] | None = None,
    rate: str = "0.001",
    fee: str = "0.0005",
    first_hours: int = 2,
) -> tuple[ForecastInputs, ForecastAggregate, PlanCostInputs]:
    inputs, views = await sample_views(db_path)
    base = inputs.base_rate.model_copy(
        update={
            "return_abs_quantiles": {"q50": stop_ratio, "q90": target_ratio, "q95": target_ratio},
        }
    )
    inputs = inputs.model_copy(
        update={
            "base_rate": base,
            "input_manifest": {
                **inputs.input_manifest,
                "base_rate_result_sha256": digest(base.model_dump(mode="json")),
            },
        }
    )
    for index, view in enumerate(views):
        changes: dict[str, object] = {
            "input_sha256": digest(make_view_binding(inputs, view.view_key, view.role)),
        }
        if vector is not None:
            up, down, neutral = vector
            changes.update(
                {
                    "probabilities": {"up": up, "down": down, "neutral": neutral},
                    "base_rate_deltas": {
                        "up": up,
                        "down": down,
                        "neutral": float(Decimal(str(neutral)) - 1),
                    },
                }
            )
        views[index] = view.model_copy(update=changes)
    costs = cost_case(inputs, rate=rate, fee=fee, first_hours=first_hours)
    return inputs, aggregate_views(inputs, views), costs


def cost_case(inputs: ForecastInputs, *, rate: str, fee: str, first_hours: int) -> PlanCostInputs:
    known = inputs.as_of - timedelta(seconds=1)
    first = inputs.as_of + timedelta(hours=first_hours)
    following = first + timedelta(hours=8)
    raw: dict[str, JsonValue] = {
        "instType": "SWAP",
        "instId": "BTC-USDT-SWAP",
        "fundingRate": rate,
        "fundingTime": str(int(first.timestamp() * 1000)),
        "nextFundingTime": str(int(following.timestamp() * 1000)),
        "ts": str(int(known.timestamp() * 1000)),
        "synthetic": True,
    }
    policy = initial_paper_cost_policy(known).model_copy(
        update={
            "taker_entry_rate": fee,
            "taker_exit_rate": fee,
        }
    )
    return PlanCostInputs(
        run_id=inputs.run_id,
        symbol=inputs.symbol,
        horizon=inputs.horizon,
        as_of=inputs.as_of,
        target_end=inputs.target_end,
        policy=policy,
        quote=FundingQuote(
            symbol=inputs.symbol,
            known_at=known,
            funding_rate=rate,
            funding_time=first,
            next_funding_time=following,
            source_id=funding_source_id(inputs.symbol, raw),
            raw=raw,
        ),
    )
