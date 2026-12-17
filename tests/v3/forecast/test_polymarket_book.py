"""完整不排序书本以全部level求价，报价不是物理概率或交易许可。"""

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.polymarket_book import parse_book
from packages.core_v3.forecast.polymarket_parser import parse_market
from packages.core_v3.research.state_machine import JsonValue
from tests.v3.forecast.polymarket_fixtures import AT, book, encoded, market


def test_unordered_levels_keep_original_strings_and_compute_decimal_midpoint() -> None:
    result = parse_book(
        encoded(book()), market=parse_market(encoded(market()), market_id="123"), asset_id="333"
    )
    assert result.best_bid == "0.59" and result.best_ask == "0.6100"
    assert result.midpoint == "0.6" and result.spread == "0.02"
    assert result.timestamp == AT and result.bids[0].price == "0.5800"


@pytest.mark.parametrize(
    "key,value",
    [
        ("market", "0x" + "b" * 64),
        ("asset_id", "444"),
        ("timestamp", None),
        ("timestamp", True),
        ("timestamp", "NaN"),
        ("bids", []),
        ("asks", [{"price": "0.5", "size": "1"}]),
        ("bids", [{"price": "0.6", "size": "-1"}]),
        ("asks", [{"price": "1.1", "size": "1"}]),
        ("bids", [{"price": 0.6, "size": "2"}]),
    ],
)
def test_empty_crossed_foreign_or_nonfinite_books_are_unavailable(
    key: str, value: JsonValue
) -> None:
    raw = book()
    raw[key] = value
    with pytest.raises(CoreError):
        parse_book(
            encoded(raw), market=parse_market(encoded(market()), market_id="123"), asset_id="333"
        )
