"""Gamma显式version决定资产数组；不做标题匹配或概率归一化。"""

from datetime import datetime
from decimal import DecimalException

from pydantic import TypeAdapter

from packages.core_v3.forecast.polymarket_models import (
    OutcomeToken,
    PolymarketMarket,
    bad,
    decoded,
    text,
)
from packages.core_v3.research.state_machine import JsonValue


def strings(value: JsonValue, *, encoded: bool) -> list[str]:
    raw = decoded(text(value)) if encoded else value
    return TypeAdapter(list[str]).validate_python(raw, strict=True)


def parse_market(body: bytes, *, market_id: str) -> PolymarketMarket:
    try:
        raw = decoded(body)
        if not isinstance(raw, dict) or raw.get("id") != market_id:
            raise ValueError("市场身份不一致。")
        version = raw.get("version")
        if version not in ("v1", "v2"):
            raise ValueError("源协议缺失或不支持。")
        labels = strings(raw.get("outcomes"), encoded=True)
        prices = strings(raw.get("outcomePrices"), encoded=True)
        ids = strings(
            raw.get("clobTokenIds") if version == "v1" else raw.get("positionIds"),
            encoded=version == "v1",
        )
        if not len(labels) == len(prices) == len(ids):
            raise ValueError("标签、价格和资产ID须逐index完整对应。")
        return PolymarketMarket.model_validate(
            {
                "market_id": raw["id"],
                "condition_id": raw.get("conditionId"),
                "version": version,
                "question": raw.get("question"),
                "description": raw.get("description"),
                "resolution_source": raw.get("resolutionSource"),
                "end_date": datetime.fromisoformat(text(raw.get("endDate"))),
                "updated_at": datetime.fromisoformat(text(raw.get("updatedAt"))),
                "active": raw.get("active"),
                "closed": raw.get("closed"),
                "enable_order_book": raw.get("enableOrderBook"),
                "outcomes": tuple(
                    OutcomeToken(label=label, asset_id=asset, gamma_price=quote)
                    for label, asset, quote in zip(labels, ids, prices, strict=True)
                ),
            }
        )
    except (ValueError, TypeError, KeyError, OverflowError, DecimalException) as error:
        raise bad("polymarket_market_invalid") from error
