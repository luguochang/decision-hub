"""协议必须由源version指定，标签/价格/token严格按index对应。"""

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.polymarket_parser import parse_market
from packages.core_v3.research.state_machine import JsonValue
from tests.v3.forecast.polymarket_fixtures import encoded, market


@pytest.mark.parametrize("version,assets", [("v1", ("111", "222")), ("v2", ("333", "444"))])
def test_explicit_version_selects_ids_without_inference_or_price_normalization(
    version: str, assets: tuple[str, str]
) -> None:
    value = parse_market(encoded(market(version)), market_id="123")
    assert tuple(o.asset_id for o in value.outcomes) == assets
    assert tuple(o.label for o in value.outcomes) == ("Yes", "No")
    assert tuple(o.gamma_price for o in value.outcomes) == ("0.6000", "0.30000")
    assert value.version == version and value.description == "Synthetic exact resolution rules"


@pytest.mark.parametrize(
    "key,value",
    [
        ("version", None),
        ("version", 2),
        ("version", "v3"),
        ("description", ""),
        ("resolutionSource", None),
        ("active", 1),
        ("positionIds", ["333", "333"]),
        ("outcomes", '["Yes","Yes"]'),
        ("outcomePrices", '["NaN","0.3"]'),
        ("outcomePrices", "[0.6,0.4]"),
        ("positionIds", '["333","444"]'),
        ("conditionId", "wrong"),
        ("updatedAt", "2026-10-24T00:00:00"),
    ],
)
def test_missing_unknown_or_inconsistent_source_is_not_a_default_anchor(
    key: str, value: JsonValue
) -> None:
    raw = market()
    raw[key] = value
    with pytest.raises(CoreError):
        parse_market(encoded(raw), market_id="123")


def test_duplicate_outer_and_inner_json_and_foreign_market_are_rejected() -> None:
    for raw in (b'{"id":"123","id":"456"}', encoded(market()).replace(b"0.6000", b"Infinity")):
        with pytest.raises(CoreError):
            parse_market(raw, market_id="123")
    with pytest.raises(CoreError):
        parse_market(encoded(market()), market_id="456")
