"""真实临时 SQLite 冻结三个成本原件，恢复不吸入晚到报价。"""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.funding_adapter import funding_data, funding_source_id
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.forecast.plan_cost_inputs import PlanCostFreezer, load_plan_cost_inputs
from packages.core_v3.forecast.plan_cost_models import initial_paper_cost_policy
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchStore

from ..feature_store.test_funding_quote import KNOWN, RAW, SYMBOL

AS_OF = KNOWN + timedelta(seconds=2)


def seed(store: FeatureStore, known_delta: int = 0, rate: str | None = None) -> None:
    raw: dict[str, JsonValue] = {**RAW, "fundingRate": RAW["fundingRate"] if rate is None else rate}
    store.write_features(
        [
            Feature(
                "funding_quote",
                SYMBOL,
                KNOWN + timedelta(seconds=known_delta),
                funding_data(SYMBOL, raw),
                funding_source_id(SYMBOL, raw),
            )
        ]
    )


def context(db_path: Path, horizon: str = "4h") -> StageContext:
    research = ResearchStore(db_path)
    run = research.create_run("synthetic-cost", SYMBOL, horizon, AS_OF)
    run = research.transition(
        run.run_id, ResearchStage.PREPARE, {"other": "preserved"}, run.version
    )
    executions = ExecutionStore(research)
    attempt = executions.begin(run)
    return StageContext(executions, run, attempt.attempt_id)


def test_three_originals_reopen_without_new_features(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
) -> None:
    seed(feature_store)
    ctx = context(db_path)
    artifacts = ArtifactStore(db_path, tmp_path / "originals")
    policy = initial_paper_cost_policy(KNOWN - timedelta(seconds=1))
    freezer = PlanCostFreezer(feature_store, artifacts, policy)
    freezer(ctx)
    frozen = load_plan_cost_inputs(ctx.run, artifacts)
    assert frozen.policy == policy and frozen.quote.raw == RAW
    assert frozen.quote.known_at == KNOWN and frozen.target_end == AS_OF + timedelta(hours=4)
    assert ctx.run.checkpoint["other"] == "preserved"
    ref = ctx.run.checkpoint["plan_cost_inputs"]
    assert isinstance(ref, dict)
    ids = [
        ref[name]
        for name in ("artifact_observation_id", "policy_observation_id", "quote_observation_id")
    ]
    assert len(set(cast(list[str], ids))) == 3
    for identity in ids:
        assert isinstance(identity, str)
        observation = artifacts.get_observation(identity)
        assert observation is not None and observation.known_at < AS_OF
        assert artifacts.read(observation.content_sha256)
    seed(feature_store, 1, "0.5")
    before = ctx.run
    feature_store.close()
    freezer(ctx)
    reopened = ArtifactStore(db_path, artifacts.directory)
    assert load_plan_cost_inputs(ctx.run, reopened) == frozen and ctx.run == before


@pytest.mark.parametrize("damage", ["no_quote", "equal_quote", "future_quote", "equal_policy"])
def test_missing_or_not_yet_known_cost_never_becomes_zero(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
    damage: str,
) -> None:
    if damage != "no_quote":
        seed(feature_store, 2 if damage == "equal_quote" else 3 if damage == "future_quote" else 0)
    ctx = context(db_path)
    policy = initial_paper_cost_policy(AS_OF if damage == "equal_policy" else KNOWN)
    before = ctx.run
    with pytest.raises(CoreError) as caught:
        PlanCostFreezer(feature_store, ArtifactStore(db_path, tmp_path / "a"), policy)(ctx)
    assert caught.value.code == ErrorCode.FEATURE_NOT_FOUND and ctx.run == before


def test_frozen_cost_reference_cannot_claim_a_different_target_clock(
    feature_store: FeatureStore, db_path: Path, tmp_path: Path
) -> None:
    seed(feature_store)
    ctx = context(db_path)
    artifacts = ArtifactStore(db_path, tmp_path / "a")
    PlanCostFreezer(feature_store, artifacts, initial_paper_cost_policy(KNOWN))(ctx)
    ref = ctx.run.checkpoint["plan_cost_inputs"]
    assert isinstance(ref, dict)
    wrong = {**ref, "target_end": (AS_OF + timedelta(hours=24)).isoformat()}
    damaged = replace(ctx.run, checkpoint={**ctx.run.checkpoint, "plan_cost_inputs": wrong})
    before = ctx.run
    with pytest.raises(CoreError) as caught:
        load_plan_cost_inputs(damaged, artifacts)
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND and ctx.run == before


def test_latest_observation_selected_but_same_time_conflict_rejected(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
) -> None:
    seed(feature_store)
    seed(feature_store, 1, "0.02")
    seed(feature_store, 2, "0.99")
    ctx = context(db_path)
    artifacts = ArtifactStore(db_path, tmp_path / "a")
    freezer = PlanCostFreezer(feature_store, artifacts, initial_paper_cost_policy(KNOWN))
    freezer(ctx)
    assert load_plan_cost_inputs(ctx.run, artifacts).quote.funding_rate == "0.02"
    seed(feature_store, 1, "-0.02")
    ctx.save_checkpoint({})
    with pytest.raises(CoreError):
        freezer(ctx)


@pytest.mark.parametrize(
    "damage", ["run", "ref_sha", "missing", "bytes", "policy_metadata", "quote_metadata"]
)
def test_restoration_verifies_originals_metadata_and_identity(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
    damage: str,
) -> None:
    seed(feature_store)
    ctx = context(db_path)
    artifacts = ArtifactStore(db_path, tmp_path / "a")
    PlanCostFreezer(feature_store, artifacts, initial_paper_cost_policy(KNOWN))(ctx)
    ref = ctx.run.checkpoint["plan_cost_inputs"]
    assert isinstance(ref, dict) and isinstance(ref["manifest_sha256"], str)
    updated = dict(ref)
    if damage == "run":
        run = replace(ctx.run, run_id="foreign")
    else:
        run = ctx.run
    if damage in ("missing", "bytes"):
        path = artifacts.directory / ref["manifest_sha256"]
        path.unlink() if damage == "missing" else path.write_bytes(b"synthetic corrupt original")
    elif damage == "ref_sha":
        updated["manifest_sha256"] = "0" * 64
    elif damage in ("policy_metadata", "quote_metadata"):
        key = "policy_observation_id" if damage == "policy_metadata" else "quote_observation_id"
        identity = ref[key]
        assert isinstance(identity, str)
        observation = artifacts.get_observation(identity)
        assert observation is not None
        false_source = artifacts.put(
            artifacts.read(observation.content_sha256),
            source_id=observation.source_id,
            source_uri="https://example.org/wrong",
            known_at=observation.known_at,
            media_type="application/json",
        )
        updated[key] = false_source.observation_id
    run = replace(run, checkpoint={**run.checkpoint, "plan_cost_inputs": updated})
    with pytest.raises(CoreError):
        load_plan_cost_inputs(run, artifacts)


def test_derived_feature_disagreement_and_changed_policy_are_explicit(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
) -> None:
    seed(feature_store)
    ctx = context(db_path)
    artifacts = ArtifactStore(db_path, tmp_path / "a")
    policy = initial_paper_cost_policy(KNOWN)
    freezer = PlanCostFreezer(feature_store, artifacts, policy)
    freezer(ctx)
    changed = policy.model_copy(update={"taker_entry_rate": "0.001"})
    with pytest.raises(CoreError):
        PlanCostFreezer(feature_store, artifacts, changed)(ctx)
    row = feature_store.get_features_as_of(SYMBOL, AS_OF, ["funding_quote"])[0]
    feature_store.write_features(
        [
            replace(
                row, known_at=KNOWN + timedelta(seconds=1), data={**row.data, "funding_rate": "0"}
            )
        ]
    )
    ctx.save_checkpoint({})
    with pytest.raises(CoreError):
        freezer(ctx)


def test_first_cost_freeze_cannot_be_attached_after_prepare(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
) -> None:
    seed(feature_store)
    ctx = context(db_path)
    executions = ExecutionStore(ResearchStore(db_path))
    run, attempt_id = ctx.run, ctx.attempt_id
    for next_stage in (ResearchStage.EVIDENCE, ResearchStage.FORECAST, ResearchStage.PLAN):
        run = executions.complete(attempt_id, next_stage, run.checkpoint, run.version)
        attempt_id = executions.begin(run).attempt_id
    late = StageContext(executions, run, attempt_id)
    with pytest.raises(CoreError) as caught:
        PlanCostFreezer(
            feature_store,
            ArtifactStore(db_path, tmp_path / "a"),
            initial_paper_cost_policy(KNOWN),
        )(late)
    assert caught.value.context["reason"] == "cost_freeze_requires_prepare"
    assert late.run == run and "plan_cost_inputs" not in late.run.checkpoint


def test_completed_prepare_attempt_cannot_register_cost_originals(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
) -> None:
    seed(feature_store)
    ctx = context(db_path)
    executions = ExecutionStore(ResearchStore(db_path))
    executions.complete(ctx.attempt_id, ResearchStage.EVIDENCE, ctx.run.checkpoint, ctx.run.version)
    artifacts = ArtifactStore(db_path, tmp_path / "a")
    with pytest.raises(CoreError) as caught:
        PlanCostFreezer(feature_store, artifacts, initial_paper_cost_policy(KNOWN))(ctx)
    assert caught.value.context["reason"] == "cost_freeze_requires_prepare"
    assert list(artifacts.directory.iterdir()) == []
