"""长周期仅加入事先声明的小时市场窗口，不把训练年灌进模型。"""

from datetime import timedelta

import pytest

from packages.core_v3.research.market_selection import current_market_selection

from .test_market_selection import AS_OF, feature


def test_24h_adds_complete_hourly_window_preserving_minute_and_all_latest_batch() -> None:
    rows = (
        feature("kline_1h", "year", hours=365 * 24),
        feature("kline_1h", "outside", hours=26),
        feature("kline_1h", "boundary", hours=25),
        feature("kline_1h", "inside", hours=2),
        feature("kline_1h", "unfinished"),
        feature("kline_1h", "early-confirm", hours=1, seconds=-1),
        feature("kline_1m", "minute", hours=1),
        feature("funding_rate", "funding", hours=24),
        feature("funding_rate", "old-funding", hours=25),
        feature("web_search", "one"),
        feature("web_search", "two"),
    )
    selected = current_market_selection(rows, AS_OF, horizon="24h")
    assert [item.source_id for item in selected] == [
        "boundary",
        "inside",
        "minute",
        "funding",
        "one",
        "two",
    ]
    assert all(any(item is row for row in rows) for item in selected)


def test_long_hourly_selection_uses_utc_close_and_true_receipt() -> None:
    row = feature("kline_1h", "offset", hours=2)
    equivalent = row.model_copy(update={"data": {"event_time": "2026-10-24T09:00:00+08:00"}})
    assert current_market_selection((equivalent,), AS_OF, horizon="24h") == (equivalent,)
    too_early = row.model_copy(update={"known_at": AS_OF - timedelta(hours=1, seconds=1)})
    assert current_market_selection((too_early,), AS_OF, horizon="24h") == ()


@pytest.mark.parametrize("horizon", ["24H", "48h", "", True])
def test_invalid_horizon_never_selects_a_different_window(horizon: str) -> None:
    with pytest.raises((ValueError, TypeError)):
        current_market_selection((), AS_OF, horizon=horizon)
