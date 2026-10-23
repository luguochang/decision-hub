"""额外训练冻结器服从同一研究时点，失败后不覆盖既有证据输入。"""

from datetime import datetime, timedelta

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.stage_prepare import PrepareStage
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchStore

from .test_stage_prepare import features


async def test_extra_freezer_runs_after_prepared_and_persists_before_evidence(
    feature_store: FeatureStore, research_store: ResearchStore, as_of: datetime
) -> None:
    feature_store.write_features(features(as_of))
    research_store.create_run("training", "BTC-USDT-PERP", "4h", as_of)
    calls: list[str] = []

    def freeze(context: StageContext) -> None:
        assert "prepared" in context.run.checkpoint
        assert context.run.stage is ResearchStage.PREPARE and context.run.as_of == as_of
        calls.append(context.attempt_id)
        context.save_checkpoint({**context.run.checkpoint, "synthetic_training": "frozen"})

    run = await ResearchRunner(
        research_store,
        {ResearchStage.PREPARE: PrepareStage(feature_store, extra_freezer=freeze)},
    ).run_until("training", ResearchStage.PREPARE)
    assert len(calls) == 1 and run.stage is ResearchStage.EVIDENCE
    assert run.checkpoint["synthetic_training"] == "frozen"
    assert research_store.get_run("training") == run


async def test_missing_evidence_inputs_do_not_invoke_extra_freezer(
    feature_store: FeatureStore, research_store: ResearchStore, as_of: datetime
) -> None:
    research_store.create_run("missing", "BTC-USDT-PERP", "4h", as_of)

    def freeze(context: StageContext) -> None:
        raise AssertionError("证据输入缺失时不得进入额外训练冻结。")

    with pytest.raises(CoreError) as caught:
        await ResearchRunner(
            research_store,
            {ResearchStage.PREPARE: PrepareStage(feature_store, extra_freezer=freeze)},
        ).run_until("missing", ResearchStage.PREPARE)
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND


async def test_training_failure_resume_keeps_original_prepared_despite_late_features(
    feature_store: FeatureStore, research_store: ResearchStore, as_of: datetime
) -> None:
    feature_store.write_features(features(as_of))
    research_store.create_run("resume", "BTC-USDT-PERP", "4h", as_of)
    prepared: list[JsonValue] = []

    def freeze(context: StageContext) -> None:
        prepared.append(context.run.checkpoint["prepared"])
        if len(prepared) == 1:
            context.save_checkpoint({**context.run.checkpoint, "synthetic_attempt": "saved"})
            raise CoreError(ErrorCode.BASE_RATE_INSUFFICIENT, "合成训练集尚未就绪。")

    runner = ResearchRunner(
        research_store,
        {ResearchStage.PREPARE: PrepareStage(feature_store, extra_freezer=freeze)},
    )
    with pytest.raises(CoreError) as caught:
        await runner.run_until("resume", ResearchStage.PREPARE)
    assert caught.value.code is ErrorCode.BASE_RATE_INSUFFICIENT
    feature_store.write_features(
        [Feature("oi", "BTC-USDT-PERP", as_of - timedelta(minutes=2), {}, "synthetic:late")]
    )
    run = await runner.resume_failed("resume", ResearchStage.PREPARE)
    assert prepared[0] == prepared[1] == run.checkpoint["prepared"]
    assert run.checkpoint["synthetic_attempt"] == "saved"
    assert run.stage is ResearchStage.EVIDENCE
