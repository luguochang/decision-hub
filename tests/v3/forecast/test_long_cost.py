"""长周期成本保持原字段，只扩展事前冻结的目标时钟。"""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.plan_cost_inputs import PlanCostFreezer, load_plan_cost_inputs
from packages.core_v3.forecast.plan_cost_models import PlanCostInputs, initial_paper_cost_policy
from packages.core_v3.horizons import Horizon, horizon_hours
from packages.core_v3.research.artifacts import ArtifactStore

from .test_plan_cost_inputs import AS_OF, KNOWN, context, seed


@pytest.mark.parametrize("horizon", ["24h", "72h"])
def test_long_cost_freezes_originals_and_restores_without_late_quotes(
    feature_store: FeatureStore, db_path: Path, tmp_path: Path, horizon: Horizon
) -> None:
    seed(feature_store)
    ctx = context(db_path, horizon)
    artifacts = ArtifactStore(db_path, tmp_path / "long-cost")
    freezer = PlanCostFreezer(feature_store, artifacts, initial_paper_cost_policy(KNOWN))
    freezer(ctx)
    original = load_plan_cost_inputs(ctx.run, artifacts)
    assert original.horizon == horizon
    assert original.target_end == AS_OF + timedelta(hours=horizon_hours(horizon))
    assert original.quote.known_at < AS_OF and original.policy.configured_at < AS_OF
    assert set(original.model_dump()) == {
        "run_id",
        "symbol",
        "horizon",
        "as_of",
        "target_end",
        "policy",
        "quote",
    }
    seed(feature_store, 1, "0.9")
    checkpoint = ctx.run.checkpoint
    feature_store.close()
    freezer(ctx)
    assert ctx.run.checkpoint == checkpoint
    assert load_plan_cost_inputs(ctx.run, ArtifactStore(db_path, artifacts.directory)) == original
    wrong_run = replace(ctx.run, horizon="4h")
    with pytest.raises(CoreError):
        load_plan_cost_inputs(wrong_run, artifacts)
    broken = original.model_dump(mode="python")
    broken["target_end"] = AS_OF + timedelta(hours=4)
    with pytest.raises(ValidationError):
        PlanCostInputs.model_validate(broken)


@pytest.mark.parametrize("horizon", ["24h", "72h"])
def test_long_policy_and_quote_still_must_precede_the_new_run(
    feature_store: FeatureStore, db_path: Path, tmp_path: Path, horizon: Horizon
) -> None:
    seed(feature_store)
    ctx = context(db_path, horizon)
    artifacts = ArtifactStore(db_path, tmp_path / "long-cost")
    with pytest.raises(CoreError):
        PlanCostFreezer(feature_store, artifacts, initial_paper_cost_policy(AS_OF))(ctx)
    assert "plan_cost_inputs" not in ctx.run.checkpoint
    assert list(artifacts.directory.iterdir()) == []
