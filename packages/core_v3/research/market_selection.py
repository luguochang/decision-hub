"""普通市场信息集预先限定时窗，所有选入原件继续冻结与归档。"""

from datetime import datetime, timedelta

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.prepared import PreparedFeature, utc_datetime

LATEST_TYPES = frozenset({"oi", "funding_quote", "web_search"})
WINDOWS = {"kline_1m": timedelta(hours=4), "funding_rate": timedelta(hours=24)}


def _within(item: PreparedFeature, as_of: datetime) -> bool:
    value = item.data.get("event_time")
    if not isinstance(value, str):
        raise ValueError("窗口特征缺少事件时点。")
    event = utc_datetime(datetime.fromisoformat(value))
    completed = event + timedelta(minutes=1) if item.feature_type == "kline_1m" else event
    return as_of - WINDOWS[item.feature_type] <= completed <= as_of and completed <= item.known_at


def current_market_selection(
    rows: tuple[PreparedFeature, ...], as_of: datetime
) -> tuple[PreparedFeature, ...]:
    try:
        at = utc_datetime(as_of)
        known = tuple(item for item in rows if item.known_at < at)
        if any(item.feature_type not in LATEST_TYPES | WINDOWS.keys() for item in known):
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
                else _within(item, at)
            )
        )
    except (ValueError, TypeError, KeyError, OverflowError) as error:
        raise CoreError(
            ErrorCode.FEATURE_NOT_FOUND,
            "当前市场窗口来源不合规。",
            reason="market_selection_invalid",
        ) from error
