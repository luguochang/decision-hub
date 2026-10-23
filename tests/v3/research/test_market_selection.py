"""预声明市场窗口限制增长量，选入窗口的原件仍全部保留。"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.research.market_selection import current_market_selection
from packages.core_v3.research.prepared import PreparedFeature
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.stage_prepare import PrepareStage
from packages.core_v3.research.state_machine import ResearchStage, ResearchStore

AS_OF = datetime(2026, 10, 24, 3, tzinfo=UTC)


def feature(kind: str, source: str, *, hours: int = 0, seconds: int = -1) -> PreparedFeature:
    return PreparedFeature(
        feature_type=kind,
        symbol="BTC-USDT-PERP",
        source_id=source,
        known_at=AS_OF + timedelta(seconds=seconds),
        data={"event_time": (AS_OF - timedelta(hours=hours)).isoformat()},
    )


def test_windows_keep_every_selected_row_and_latest_snapshot_batch() -> None:
    latest_complete = feature("kline_1m", "complete-latest").model_copy(
        update={"data": {"event_time": (AS_OF - timedelta(minutes=2)).isoformat()}}
    )
    rows = (
        feature("kline_1m", "minute-before", hours=5),
        feature("kline_1m", "minute-start", hours=4),
        feature("kline_1m", "minute-latest", seconds=-1),
        latest_complete,
        feature("funding_rate", "funding-before", hours=25),
        feature("funding_rate", "funding-boundary", hours=24),
        feature("funding_rate", "funding-middle", hours=8),
        feature("oi", "old-oi", seconds=-2),
        feature("oi", "new-oi"),
        feature("funding_quote", "quote"),
        feature("web_search", "old-search", seconds=-2),
        feature("web_search", "web-key"),
        feature("web_search", "web-counter"),
    )
    selected = current_market_selection(rows, AS_OF)
    assert [row.source_id for row in selected] == [
        "minute-start",
        "complete-latest",
        "funding-boundary",
        "funding-middle",
        "new-oi",
        "quote",
        "web-key",
        "web-counter",
    ]
    assert all(any(row is original for original in rows) for row in selected)


@pytest.mark.parametrize("event", ["bad", "2026-10-24T02:00:00"])
def test_invalid_window_clock_is_rejected_instead_of_silently_skipped(event: str) -> None:
    row = feature("kline_1m", "bad-time").model_copy(update={"data": {"event_time": event}})
    with pytest.raises(CoreError) as error:
        current_market_selection((row,), AS_OF)
    assert error.value.code is ErrorCode.FEATURE_NOT_FOUND


async def test_selector_cannot_fabricate_or_mutate_source_before_freeze(db_path: Path) -> None:
    with FeatureStore(db_path) as store:
        store.write_features(
            [
                Feature(
                    "oi", "BTC-USDT-PERP", AS_OF - timedelta(seconds=1), {"oi": "1"}, "real-source"
                )
            ]
        )
        runs = ResearchStore(db_path)
        run = runs.create_run("selection", "BTC-USDT-PERP", "4h", AS_OF)

        def fabricate(
            rows: tuple[PreparedFeature, ...], at: datetime
        ) -> tuple[PreparedFeature, ...]:
            return (rows[0].model_copy(update={"data": {"oi": "999"}}),)

        stage = PrepareStage(store, feature_types=("oi",), feature_selector=fabricate)
        with pytest.raises(CoreError) as error:
            await ResearchRunner(runs, {ResearchStage.PREPARE: stage}).run_until(
                run.run_id, ResearchStage.PREPARE
            )
        assert error.value.code is ErrorCode.FEATURE_NOT_FOUND
        failed = runs.get_run(run.run_id)
        assert failed is not None and "prepared" not in failed.checkpoint


def test_early_confirmed_observation_is_preserved_but_not_selected_after_close() -> None:
    opened = datetime(2026, 10, 23, 20, 6, tzinfo=UTC)
    early = PreparedFeature(
        feature_type="kline_1m",
        symbol="BTC-USDT-PERP",
        source_id="same-raw-original",
        known_at=opened + timedelta(seconds=58, microseconds=208482),
        data={"event_time": opened.isoformat(), "close": "81260.5"},
    )
    later = early.model_copy(update={"known_at": opened + timedelta(minutes=1, seconds=28)})
    as_of = opened + timedelta(minutes=1, seconds=30)
    assert current_market_selection((early, later), as_of) == (later,)
    assert early.known_at == opened + timedelta(seconds=58, microseconds=208482)
