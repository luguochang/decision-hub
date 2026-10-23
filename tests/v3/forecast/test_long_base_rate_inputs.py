"""长周期版本真实冻结到临时 SQLite，恢复只读捕获的小时原件。"""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.base_rate_inputs import BaseRateFreezer, load_base_rate_inputs
from packages.core_v3.forecast.base_rate_models import HourlyCandle, base_rate_config
from packages.core_v3.horizons import Horizon
from packages.core_v3.research.artifacts import ArtifactStore

from .test_base_rate import AS_OF, candles
from .test_base_rate_inputs import make_context, seed


@pytest.mark.parametrize("horizon", ["24h", "72h"])
def test_long_freezer_reopens_captured_configuration_and_originals_without_query(
    feature_store: FeatureStore, db_path: Path, tmp_path: Path, horizon: Horizon
) -> None:
    seed(feature_store, candles(2000))
    ctx = make_context(db_path, horizon)
    artifacts = ArtifactStore(db_path, tmp_path / "long-originals")
    freezer = BaseRateFreezer(feature_store, artifacts, base_rate_config(horizon))
    freezer(ctx)
    frozen = load_base_rate_inputs(ctx.run, artifacts)
    assert frozen.schema_version == frozen.config.version == 2
    assert frozen.horizon == horizon and len(frozen.candles) == 2000
    old = candles(2000)[0]
    seed(feature_store, (replace_candle_known(old),))
    feature_store.close()
    before = ctx.run
    freezer(ctx)
    assert ctx.run == before
    assert load_base_rate_inputs(ctx.run, ArtifactStore(db_path, artifacts.directory)) == frozen
    with pytest.raises(CoreError):
        load_base_rate_inputs(replace(ctx.run, horizon="4h"), artifacts)
    with pytest.raises(CoreError):
        BaseRateFreezer(feature_store, artifacts, base_rate_config("4h"))(ctx)


def replace_candle_known(item: HourlyCandle) -> HourlyCandle:
    return item.model_copy(
        update={"known_at": AS_OF - timedelta(microseconds=1), "source_id": "synthetic:late"}
    )


@pytest.mark.parametrize("horizon", ["24h", "72h"])
def test_freezer_uses_declared_year_window_instead_of_always_cutting_at_one_year(
    feature_store: FeatureStore, db_path: Path, tmp_path: Path, horizon: Horizon
) -> None:
    bars = candles(366 * 24 + 25)
    seed(feature_store, bars)
    ctx = make_context(db_path, horizon)
    artifacts = ArtifactStore(db_path, tmp_path / "long-originals")
    config = base_rate_config(horizon)
    BaseRateFreezer(feature_store, artifacts, config)(ctx)
    frozen = load_base_rate_inputs(ctx.run, artifacts)
    lower = AS_OF - timedelta(days=config.window_days, hours=25)
    assert len(frozen.candles) == sum(item.open_at >= lower for item in bars)
    assert all(item.open_at >= lower for item in frozen.candles)
    assert (frozen.candles[0].open_at == bars[0].open_at) is (horizon == "72h")
