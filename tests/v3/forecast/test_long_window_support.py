"""纯业务长周期材料全部合成；真实Store与原生回放另由纵向测试负责。"""

from datetime import timedelta
from pathlib import Path
from typing import cast

from packages.core_v3.forecast.aggregation_models import ForecastAggregate
from packages.core_v3.forecast.aggregator import aggregate_views
from packages.core_v3.forecast.base_rate import calculate_base_rate
from packages.core_v3.forecast.base_rate_models import (
    BaseRateInputs,
    BaseRateResult,
    base_rate_config,
)
from packages.core_v3.forecast.bindings import FORECAST_ROLES
from packages.core_v3.forecast.input_models import ForecastInputs, digest, minute_reference
from packages.core_v3.forecast.llm_adjuster import LlmAdjuster
from packages.core_v3.forecast.llm_models import ForecastView
from packages.core_v3.forecast.long_window_models import long_window_binding
from packages.core_v3.forecast.plan_cost_models import PlanCostInputs
from packages.core_v3.horizons import Horizon, horizon_hours
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.prepared import PreparedInformationSet
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchStore

from .test_base_rate import AS_OF, candles
from .test_llm_adjuster import ProofExecutor, synthetic_evidence, synthetic_reference
from .test_plan_support import cost_case


def _synthetic_base(horizon: Horizon) -> BaseRateResult:
    base = calculate_base_rate(
        BaseRateInputs(
            schema_version=2,
            run_id="synthetic-run",
            symbol="BTC-USDT-PERP",
            horizon=horizon,
            as_of=AS_OF,
            config=base_rate_config(horizon),
            candles=candles(2000 if horizon == "24h" else 5000),
        )
    )
    # 显式合成的非零价距只核纯方案数学，不冒充平价样本的实际分位数。
    return base.model_copy(
        update={"return_abs_quantiles": {"q50": "0.02", "q90": "0.05", "q95": "0.05"}}
    )


def long_setup(db_path: Path, horizon: Horizon) -> tuple[StageContext, ForecastInputs]:
    runs = ResearchStore(db_path)
    run = runs.create_run("synthetic-run", "BTC-USDT-PERP", horizon, AS_OF)
    reference = synthetic_reference()
    prepared = PreparedInformationSet(
        run_id=run.run_id,
        symbol="BTC-USDT-PERP",
        horizon=horizon,
        as_of=AS_OF,
        features=(reference,),
        missing_feature_types=(),
    )
    evidence = synthetic_evidence(run.run_id).model_copy(update={"horizon": horizon})
    base = _synthetic_base(horizon)
    checkpoint: dict[str, JsonValue] = {
        "prepared": cast(dict[str, JsonValue], prepared.model_dump(mode="json")),
        "evidence": cast(dict[str, JsonValue], evidence.model_dump(mode="json")),
        "base_rate_inputs": {"synthetic": True, "manifest_sha256": base.manifest_sha256},
    }
    raw_reference = minute_reference(reference, "synthetic:reference-artifact").model_dump(
        mode="json"
    )
    manifest: dict[str, JsonValue] = {
        "prepared_sha256": digest(checkpoint["prepared"]),
        "evidence_sha256": digest(checkpoint["evidence"]),
        "base_rate_reference_sha256": digest(checkpoint["base_rate_inputs"]),
        "base_rate_result_sha256": digest(base.model_dump(mode="json")),
        "reference": cast(dict[str, JsonValue], raw_reference),
        "reference_sha256": digest(raw_reference),
        **long_window_binding(run_id=run.run_id, symbol=run.symbol, horizon=horizon, as_of=AS_OF),
    }
    for stage in (ResearchStage.PREPARE, ResearchStage.EVIDENCE, ResearchStage.FORECAST):
        run = runs.transition(run.run_id, stage, checkpoint, run.version)
    executions = ExecutionStore(runs)
    attempt = executions.begin(run)
    context = StageContext(executions, run, attempt.attempt_id)
    inputs = ForecastInputs(
        run_id=run.run_id,
        symbol="BTC-USDT-PERP",
        horizon=horizon,
        as_of=AS_OF,
        target_end=AS_OF + timedelta(hours=horizon_hours(horizon)),
        base_rate=base,
        evidence=evidence,
        input_manifest=manifest,
        reference_price=cast(str, reference.data["close"]),
        reference_at=AS_OF - timedelta(minutes=1),
        reference_known_at=reference.known_at,
        reference_source_id=reference.source_id,
    )
    return context, inputs


async def long_case(
    db_path: Path,
    horizon: Horizon,
) -> tuple[ForecastInputs, ForecastAggregate, PlanCostInputs]:
    context, inputs = long_setup(db_path, horizon)
    views: list[ForecastView] = []
    for key, role in FORECAST_ROLES:
        view = await LlmAdjuster(ProofExecutor()).estimate(context, inputs, view_key=key, role=role)
        views.append(
            view.model_copy(
                update={
                    "session_id": f"synthetic:session:{key}",
                    "request_id": f"synthetic:request:{key}",
                    "cassette_id": f"synthetic:cassette:{key}",
                }
            )
        )
    costs = cost_case(inputs, rate="0.001", fee="0.0005", first_hours=2)
    return inputs, aggregate_views(inputs, views), costs
