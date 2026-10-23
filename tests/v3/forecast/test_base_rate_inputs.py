"""真实临时存储证明训练清单独立冻结，重启后不吸入晚到历史。"""

from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.forecast.base_rate import calculate_base_rate
from packages.core_v3.forecast.base_rate_inputs import BaseRateFreezer, load_base_rate_inputs
from packages.core_v3.forecast.base_rate_models import HourlyCandle
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import ResearchStage, ResearchStore

from .test_base_rate import AS_OF, candles


def seed(store: FeatureStore, bars: tuple[HourlyCandle, ...] | None = None) -> None:
    store.write_features(
        [
            Feature(
                "kline_1h",
                "BTC-USDT-PERP",
                item.known_at,
                {
                    "event_time": item.open_at.isoformat(),
                    "open": item.open,
                    "high": item.high,
                    "low": item.low,
                    "close": item.close,
                    "volume": item.volume,
                    "volume_ccy": item.volume_ccy,
                    "volume_quote": item.volume_quote,
                    "raw": list(item.raw),
                },
                item.source_id,
            )
            for item in (candles() if bars is None else bars)
        ]
    )


def test_freezer_reopens_original_without_querying_new_rows(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
) -> None:
    seed(feature_store)
    research = ResearchStore(db_path)
    run = research.create_run("synthetic-run", "BTC-USDT-PERP", "4h", AS_OF)
    run = research.transition(
        run.run_id, ResearchStage.PREPARE, {"other": "preserved"}, run.version
    )
    executions = ExecutionStore(research)
    attempt = executions.begin(run)
    context = StageContext(executions, run, attempt.attempt_id)
    artifacts = ArtifactStore(db_path, tmp_path / "training-originals")
    freezer = BaseRateFreezer(feature_store, artifacts)
    freezer(context)
    frozen = load_base_rate_inputs(context.run, artifacts)
    assert len(frozen.candles) == 500 and context.run.checkpoint["other"] == "preserved"
    assert "prepared" not in context.run.checkpoint
    old = candles()[0]
    feature_store.write_features(
        [
            Feature(
                "kline_1h",
                "BTC-USDT-PERP",
                AS_OF - timedelta(microseconds=1),
                {
                    "event_time": old.open_at.isoformat(),
                    "open": old.open,
                    "high": old.high,
                    "low": old.low,
                    "close": old.close,
                    "volume": old.volume,
                    "volume_ccy": old.volume_ccy,
                    "volume_quote": old.volume_quote,
                    "raw": list(old.raw),
                },
                "synthetic:late",
            )
        ]
    )
    feature_store.close()
    freezer(context)
    reopened = ArtifactStore(db_path, artifacts.directory)
    assert load_base_rate_inputs(context.run, reopened) == frozen


def test_foreign_manifest_reference_is_rejected(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
) -> None:
    seed(feature_store)
    research = ResearchStore(db_path)
    first = research.create_run("r1", "BTC-USDT-PERP", "4h", AS_OF)
    first = research.transition("r1", ResearchStage.PREPARE, {}, first.version)
    executions = ExecutionStore(research)
    attempt = executions.begin(first)
    context = StageContext(executions, first, attempt.attempt_id)
    artifacts = ArtifactStore(db_path, tmp_path / "originals")
    BaseRateFreezer(feature_store, artifacts)(context)
    second = research.create_run("r2", "BTC-USDT-PERP", "4h", AS_OF)
    second = research.transition(
        "r2", ResearchStage.PREPARE, context.run.checkpoint, second.version
    )
    with pytest.raises(CoreError):
        load_base_rate_inputs(second, artifacts)


def make_context(db_path: Path, horizon: str = "4h") -> StageContext:
    research = ResearchStore(db_path)
    run = research.create_run("r1", "BTC-USDT-PERP", horizon, AS_OF)
    run = research.transition("r1", ResearchStage.PREPARE, {"other": "preserved"}, run.version)
    executions = ExecutionStore(research)
    attempt = executions.begin(run)
    return StageContext(executions, run, attempt.attempt_id)


@pytest.mark.parametrize(
    "horizon,reason", [("4h", "no_hourly_candles"), ("24h", "unsupported_horizon")]
)
def test_empty_or_unsupported_training_never_writes_a_fake_checkpoint(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
    horizon: str,
    reason: str,
) -> None:
    context = make_context(db_path, horizon)
    before = context.run
    with pytest.raises(CoreError) as caught:
        BaseRateFreezer(feature_store, ArtifactStore(db_path, tmp_path / "originals"))(context)
    assert caught.value.context["reason"] == reason
    assert context.run == before


def test_freezer_filters_equal_future_and_outside_window_rows_before_parsing(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
) -> None:
    seed(feature_store)
    feature_store.write_features(
        [
            Feature(
                "kline_1h",
                "BTC-USDT-PERP",
                known,
                {"event_time": opened.isoformat(), "raw": ["bad original outside input set"]},
                source,
            )
            for known, opened, source in (
                (AS_OF, AS_OF - timedelta(hours=1), "synthetic:equal"),
                (AS_OF + timedelta(microseconds=1), AS_OF - timedelta(hours=1), "synthetic:future"),
                (AS_OF - timedelta(seconds=1), AS_OF - timedelta(days=367), "synthetic:too-old"),
            )
        ]
    )
    context = make_context(db_path)
    artifacts = ArtifactStore(db_path, tmp_path / "originals")
    BaseRateFreezer(feature_store, artifacts)(context)
    assert len(load_base_rate_inputs(context.run, artifacts).candles) == 500


@pytest.mark.parametrize("mutation", ["before_close", "raw_disagrees", "unconfirmed"])
def test_invalid_original_within_window_fails_without_replacing_checkpoint(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
    mutation: str,
) -> None:
    item = candles()[0]
    data = {
        "event_time": item.open_at.isoformat(),
        "open": item.open,
        "high": item.high,
        "low": item.low,
        "close": item.close,
        "volume": item.volume,
        "volume_ccy": item.volume_ccy,
        "volume_quote": item.volume_quote,
        "raw": list(item.raw),
    }
    known = item.known_at
    if mutation == "before_close":
        known = item.close_at - timedelta(microseconds=1)
    elif mutation == "raw_disagrees":
        data["close"] = "101"
    else:
        raw = list(item.raw)
        raw[-1] = "0"
        data["raw"] = raw
    feature_store.write_features(
        [Feature("kline_1h", "BTC-USDT-PERP", known, data, item.source_id)]
    )
    context = make_context(db_path)
    before = context.run
    with pytest.raises(CoreError) as caught:
        BaseRateFreezer(feature_store, ArtifactStore(db_path, tmp_path / "originals"))(context)
    assert caught.value.context["reason"] == "invalid_hourly_original"
    assert context.run == before


@pytest.mark.parametrize("damage", ["missing", "bytes", "reference"])
def test_frozen_original_must_exist_and_match_its_recorded_sha_and_identity(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
    damage: str,
) -> None:
    seed(feature_store)
    context = make_context(db_path)
    artifacts = ArtifactStore(db_path, tmp_path / "originals")
    BaseRateFreezer(feature_store, artifacts)(context)
    reference = context.run.checkpoint["base_rate_inputs"]
    assert isinstance(reference, dict) and isinstance(reference["manifest_sha256"], str)
    original = artifacts.directory / reference["manifest_sha256"]
    if damage == "missing":
        original.unlink()
    elif damage == "bytes":
        original.write_bytes(b"synthetic corrupt original")
    else:
        context.save_checkpoint(
            {**context.run.checkpoint, "base_rate_inputs": {**reference, "run_id": "foreign"}}
        )
    before = context.run
    with pytest.raises(CoreError):
        BaseRateFreezer(feature_store, artifacts)(context)
    assert context.run == before


def test_full_training_window_retains_real_warmup_for_the_first_label_anchor(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
) -> None:
    bars = candles(365 * 24 + 25)[1:]
    seed(feature_store, bars)
    context = make_context(db_path)
    artifacts = ArtifactStore(db_path, tmp_path / "originals")
    BaseRateFreezer(feature_store, artifacts)(context)
    frozen = load_base_rate_inputs(context.run, artifacts)
    assert len(frozen.candles) == len(bars)
    assert frozen.config.warmup_hours == 25
    result = calculate_base_rate(frozen)
    start = AS_OF - timedelta(days=365)
    first_anchor = start.replace(hour=4, minute=0)
    assert result.samples[0].anchor == first_anchor
    assert result.excluded_counts["missing_history"] == 0
    assert all(start <= sample.anchor and sample.end <= AS_OF for sample in result.samples)
    assert result.observed_start < result.window_start
    assert result.observed_end == AS_OF.replace(minute=0)
