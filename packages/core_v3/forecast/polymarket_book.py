"""全部书本层保留原价量，不能将metadata更新时间当报价时钟。"""

from datetime import UTC, datetime, timedelta
from decimal import DecimalException

from pydantic import TypeAdapter

from packages.core_v3.forecast.polymarket_models import (
    BookLevel,
    PolymarketBook,
    PolymarketMarket,
    bad,
    book_values,
    decoded,
    text,
)


def parse_book(body: bytes, *, market: PolymarketMarket, asset_id: str) -> PolymarketBook:
    try:
        market = PolymarketMarket.model_validate(market.model_dump(mode="python", warnings="error"))
        if asset_id not in {item.asset_id for item in market.outcomes}:
            raise ValueError("书本不是对应outcome。")
        raw = decoded(body)
        if (
            not isinstance(raw, dict)
            or raw.get("market") != market.condition_id
            or raw.get("asset_id") != asset_id
        ):
            raise ValueError("condition或outcome身份不一致。")
        stamp = text(raw.get("timestamp"))
        if not stamp.isascii() or not stamp.isdigit() or int(stamp) <= 0:
            raise ValueError("源报价毫秒时钟无效。")
        instant = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(stamp))
        bids = tuple(TypeAdapter(list[BookLevel]).validate_python(raw.get("bids"), strict=True))
        asks = tuple(TypeAdapter(list[BookLevel]).validate_python(raw.get("asks"), strict=True))
        return PolymarketBook(
            condition_id=market.condition_id,
            asset_id=asset_id,
            timestamp=instant,
            bids=bids,
            asks=asks,
            **book_values(bids, asks),
        )
    except (ValueError, TypeError, KeyError, OverflowError, DecimalException) as error:
        raise bad("polymarket_book_invalid") from error
