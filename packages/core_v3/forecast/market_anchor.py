"""公开的只读市场锚点入口；无同一命题绑定时不产生比较信号。"""

from datetime import datetime

from packages.core_v3.forecast.polymarket_models import PolymarketAnchor
from packages.core_v3.forecast.polymarket_store import PolymarketStore


def load_market_anchor(
    store: PolymarketStore, *, market_id: str, as_of: datetime, policy_observation_id: str
) -> PolymarketAnchor:
    return store.get_as_of(market_id, as_of=as_of, policy_observation_id=policy_observation_id)
