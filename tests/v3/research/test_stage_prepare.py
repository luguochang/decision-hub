"""合成特征与真实临时库验证冻结边界，不调用市场或模型。"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.prepared import PreparedInformationSet
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.stage_prepare import PrepareStage
from packages.core_v3.research.state_machine import ResearchStage, ResearchState, ResearchStore

TYPES = ("kline_1m", "funding_rate", "oi")


def features(as_of: datetime) -> list[Feature]:
    return [
        Feature(
            kind,
            "BTC-USDT-PERP",
            as_of - timedelta(seconds=1),
            {"value": "123.450000", "synthetic": True},
            f"synthetic:{kind}",
        )
        for kind in TYPES
    ]


@pytest.mark.asyncio
async def test_runner_freezes_strictly_earlier_features_and_preserves_decimal_strings(
    feature_store: FeatureStore, research_store: ResearchStore, as_of: datetime
) -> None:
    originals = features(as_of)
    feature_store.write_features(
        [
            *originals,
            Feature("oi", "BTC-USDT-PERP", as_of, {"value": "equal"}, "synthetic:equal"),
            Feature(
                "oi",
                "BTC-USDT-PERP",
                as_of + timedelta(seconds=1),
                {"value": "future"},
                "synthetic:future",
            ),
        ]
    )
    initial = research_store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    runner = ResearchRunner(research_store, {ResearchStage.PREPARE: PrepareStage(feature_store)})
    run = await runner.run_until("r1", ResearchStage.PREPARE)
    assert run.state is ResearchState.RUNNING and run.stage is ResearchStage.EVIDENCE
    snapshot = PreparedInformationSet.model_validate_json(json.dumps(run.checkpoint["prepared"]))
    assert snapshot.run_id == "r1" and snapshot.as_of == initial.as_of
    assert len(snapshot.features) == 3 and snapshot.missing_feature_types == ()
    assert {item.source_id for item in snapshot.features} == {item.source_id for item in originals}
    assert all(item.data["value"] == "123.450000" for item in snapshot.features)
    assert all(item.known_at < as_of for item in snapshot.features)
    reloaded = research_store.get_run("r1")
    assert reloaded is not None and reloaded.as_of == initial.as_of


@pytest.mark.asyncio
@pytest.mark.parametrize("available", [0, 1, 2])
async def test_missing_required_types_fail_with_frozen_boundary_instead_of_zero_fill(
    feature_store: FeatureStore, research_store: ResearchStore, as_of: datetime, available: int
) -> None:
    feature_store.write_features(features(as_of)[:available])
    research_store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    runner = ResearchRunner(research_store, {ResearchStage.PREPARE: PrepareStage(feature_store)})
    with pytest.raises(CoreError) as caught:
        await runner.run_until("r1", ResearchStage.PREPARE)
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND
    run = research_store.get_run("r1")
    assert run is not None and run.state is ResearchState.FAILED
    prepared = run.checkpoint["prepared"]
    assert isinstance(prepared, dict)
    assert prepared["as_of"] == as_of.isoformat().replace("+00:00", "Z")
    assert prepared["missing_feature_types"] == list(TYPES[available:])
    assert isinstance(prepared["features"], list) and len(prepared["features"]) == available


@pytest.mark.asyncio
async def test_reopen_resume_reuses_frozen_snapshot_despite_late_historical_insert(
    feature_store: FeatureStore, db_path: Path, as_of: datetime
) -> None:
    feature_store.write_features(features(as_of))
    store = ResearchStore(db_path)
    store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    run = store.transition("r1", ResearchStage.PREPARE, {"other": "preserved"}, 0)
    executions = ExecutionStore(store)
    attempt = executions.begin(run)
    context = StageContext(executions, run, attempt.attempt_id)
    result = await PrepareStage(feature_store).execute(context)
    frozen = result.checkpoint["prepared"]
    feature_store.write_features(
        [
            Feature(
                "oi",
                "BTC-USDT-PERP",
                as_of - timedelta(minutes=2),
                {"value": "late historical"},
                "synthetic:late",
            )
        ]
    )
    reopened = ResearchStore(db_path)
    run = await ResearchRunner(
        reopened, {ResearchStage.PREPARE: PrepareStage(feature_store)}
    ).run_until("r1", ResearchStage.PREPARE)
    assert run.stage is ResearchStage.EVIDENCE
    assert run.checkpoint == {"prepared": frozen, "other": "preserved"}


@pytest.mark.asyncio
async def test_configured_single_type_and_offset_time_are_preserved(
    feature_store: FeatureStore, research_store: ResearchStore, as_of: datetime
) -> None:
    offset = as_of.astimezone(timezone(timedelta(hours=8)))
    feature_store.write_features(
        [
            Feature(
                "oi",
                "BTC-USDT-PERP",
                offset - timedelta(seconds=1),
                {"value": "0.0000"},
                "synthetic:offset",
            )
        ]
    )
    research_store.create_run("r1", "BTC-USDT-PERP", "24h", offset)
    run = await ResearchRunner(
        research_store, {ResearchStage.PREPARE: PrepareStage(feature_store, feature_types=("oi",))}
    ).run_until("r1", ResearchStage.PREPARE)
    assert run.as_of == as_of and run.horizon == "24h"
    prepared = run.checkpoint["prepared"]
    assert isinstance(prepared, dict)
    assert prepared["missing_feature_types"] == []
