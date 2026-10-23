"""恢复校验不读取新的特征，也不改写被发现无效的冻结检查点。"""

from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.prepared import PreparedInformationSet
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.stage_prepare import PrepareStage
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchStore

from .test_stage_prepare import features


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field,value",
    [
        ("run_id", "other"),
        ("symbol", "ETH-USDT-PERP"),
        ("horizon", "72h"),
        ("as_of", "2027-01-01T00:00:00Z"),
        ("schema_version", True),
        ("missing_feature_types", []),
    ],
)
async def test_tampered_prepared_is_rejected_without_mutating_run(
    feature_store: FeatureStore,
    research_store: ResearchStore,
    as_of: datetime,
    field: str,
    value: JsonValue,
) -> None:
    feature_store.write_features(features(as_of)[:1])
    run = research_store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    run = research_store.transition("r1", ResearchStage.PREPARE, {}, run.version)
    executions = ExecutionStore(research_store)
    attempt = executions.begin(run)
    context = StageContext(executions, run, attempt.attempt_id)
    stage = PrepareStage(feature_store)
    with pytest.raises(CoreError):
        await stage.execute(context)
    prepared = context.run.checkpoint["prepared"]
    assert isinstance(prepared, dict)
    prepared[field] = value
    saved = context.save_checkpoint({"prepared": prepared})
    with pytest.raises(CoreError) as caught:
        await stage.resume(context)
    assert caught.value.code is ErrorCode.STAGE_TRANSITION_INVALID
    assert research_store.get_run("r1") == saved


@pytest.mark.asyncio
async def test_missing_snapshot_remains_frozen_after_data_is_added(
    feature_store: FeatureStore, research_store: ResearchStore, as_of: datetime
) -> None:
    research_store.create_run("r1", "BTC-USDT-PERP", "4h", as_of)
    runner = ResearchRunner(research_store, {ResearchStage.PREPARE: PrepareStage(feature_store)})
    with pytest.raises(CoreError):
        await runner.run_until("r1", ResearchStage.PREPARE)
    failed = research_store.get_run("r1")
    assert failed is not None
    frozen = failed.checkpoint
    feature_store.write_features(features(as_of))
    with pytest.raises(CoreError) as caught:
        await runner.resume_failed("r1", ResearchStage.PREPARE)
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND
    reloaded = research_store.get_run("r1")
    assert reloaded is not None and reloaded.checkpoint == frozen


def test_model_rejects_equal_time_naive_time_and_is_frozen(as_of: datetime) -> None:
    data: dict[str, object] = {
        "run_id": "r1",
        "symbol": "BTC-USDT-PERP",
        "horizon": "4h",
        "as_of": as_of,
        "features": (),
        "missing_feature_types": ("oi",),
    }
    prepared = PreparedInformationSet.model_validate(data)
    with pytest.raises(ValidationError):
        prepared.run_id = "other"
    data["as_of"] = as_of.replace(tzinfo=None)
    with pytest.raises(ValidationError):
        PreparedInformationSet.model_validate(data)
    data["as_of"] = as_of
    for instant in (as_of, as_of + timedelta(seconds=1)):
        data["missing_feature_types"] = ()
        data["features"] = (
            {
                "feature_type": "oi",
                "symbol": "BTC-USDT-PERP",
                "known_at": instant,
                "data": {"price": "1.0000"},
                "source_id": "synthetic:1",
            },
        )
        with pytest.raises(ValidationError):
            PreparedInformationSet.model_validate(data)


@pytest.mark.parametrize("types", [(), ("oi", "oi"), (" ",)])
def test_invalid_required_configuration_is_rejected(
    feature_store: FeatureStore, types: tuple[str, ...]
) -> None:
    with pytest.raises(ValueError):
        PrepareStage(feature_store, feature_types=types)
