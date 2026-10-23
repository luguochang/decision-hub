"""普通市场信息集预先限定时窗，所有选入原件继续冻结与归档。"""

from datetime import datetime, timedelta

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.horizons import horizon_hours, parse_horizon
from packages.core_v3.research.prepared import PreparedFeature, utc_datetime

LATEST_TYPES = frozenset({"oi", "funding_quote", "web_search"})
WINDOWS = {"kline_1m": timedelta(hours=4), "funding_rate": timedelta(hours=24)}


def _within(item: PreparedFeature, as_of: datetime, windows: dict[str, timedelta]) -> bool:
    value = item.data.get("event_time")
    if not isinstance(value, str):
        raise ValueError("窗口特征缺少事件时点。")
    event = utc_datetime(datetime.fromisoformat(value))
    duration = {"kline_1m": timedelta(minutes=1), "kline_1h": timedelta(hours=1)}
    completed = event + duration.get(item.feature_type, timedelta())
    return as_of - windows[item.feature_type] <= completed <= as_of and completed <= item.known_at


def market_feature_types(horizon: str = "4h") -> tuple[str, ...]:
    parsed = parse_horizon(horizon)
    original = ("kline_1m", "funding_rate", "oi", "funding_quote", "web_search")
    return original if parsed == "4h" else (*original, "kline_1h")


def current_market_selection(
    rows: tuple[PreparedFeature, ...], as_of: datetime, *, horizon: str = "4h"
) -> tuple[PreparedFeature, ...]:
    parsed = parse_horizon(horizon)
    hours = horizon_hours(parsed)
    windows = {**WINDOWS, "funding_rate": timedelta(hours=max(24, hours))}
    if parsed != "4h":
        windows["kline_1h"] = timedelta(hours=hours)
    try:
        at = utc_datetime(as_of)
        known = tuple(item for item in rows if item.known_at < at)
        if any(item.feature_type not in LATEST_TYPES | windows.keys() for item in known):
            raise ValueError("当前市场窗口不接受未声明的特征类型。")
        latest = {
            kind: max(item.known_at for item in known if item.feature_type == kind)
            for kind in LATEST_TYPES
            if any(item.feature_type == kind for item in known)
        }
        return tuple(
            item
            for item in known
            if (
                item.known_at == latest[item.feature_type]
                if item.feature_type in LATEST_TYPES
                else _within(item, at, windows)
            )
        )
    except (ValueError, TypeError, KeyError, OverflowError) as error:
        raise CoreError(
            ErrorCode.FEATURE_NOT_FOUND,
            "当前市场窗口来源不合规。",
            reason="market_selection_invalid",
        ) from error
