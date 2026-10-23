"""非平盘合成小时原件：72h终点交替方向，各锚24h RV保持同类。"""

from datetime import UTC, datetime, timedelta

from packages.core_v3.forecast.base_rate_models import HourlyCandle

from ..forecast.test_base_rate import candles


def _price(at: datetime) -> str:
    hour = (at - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(hours=1)
    next_anchor = (hour + 71) // 72
    return "100" if (next_anchor - hour) % 2 == 0 else "101"


def synthetic_72h_candles(count: int = 5400) -> tuple[HourlyCandle, ...]:
    result: list[HourlyCandle] = []
    for item in candles(count):
        opened, closed = _price(item.open_at), _price(item.close_at)
        high, low = ("101", "100") if opened != closed else (closed, closed)
        data = item.model_dump(mode="python")
        data.update(open=opened, high=high, low=low, close=closed)
        data["raw"] = (item.raw[0], opened, high, low, closed, *item.raw[5:])
        result.append(HourlyCandle.model_validate(data))
    return tuple(result)
