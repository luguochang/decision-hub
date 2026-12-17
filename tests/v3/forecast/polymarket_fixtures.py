"""明确synthetic-docshape：不是实际Polymarket市场或历史价格。"""

import json
from datetime import UTC, datetime

from packages.core_v3.research.state_machine import JsonValue

AT = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)
CONDITION = "0x" + "a" * 64


def encoded(value: JsonValue) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode()


def market(version: str = "v2") -> dict[str, JsonValue]:
    return {
        "id": "123",
        "conditionId": CONDITION,
        "version": version,
        "question": "Synthetic CPI proposition",
        "description": "Synthetic exact resolution rules",
        "resolutionSource": "https://example.test/synthetic-official-release",
        "endDate": "2026-11-01T00:00:00Z",
        "updatedAt": "2026-10-24T11:59:00Z",
        "active": True,
        "closed": False,
        "enableOrderBook": True,
        "outcomes": '["Yes","No"]',
        "outcomePrices": '["0.6000","0.30000"]',
        "clobTokenIds": '["111","222"]',
        "positionIds": ["333", "444"],
    }


def book(asset: str = "333") -> dict[str, JsonValue]:
    return {
        "market": CONDITION,
        "asset_id": asset,
        "timestamp": str(int(AT.timestamp() * 1000)),
        "bids": [{"price": "0.5800", "size": "12"}, {"price": "0.59", "size": "5.50"}],
        "asks": [{"price": "0.650", "size": "7"}, {"price": "0.6100", "size": "6"}],
    }
