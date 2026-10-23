"""真实字段与手算单位交叉核验，原receipt不能早于实际采集。"""

import pytest

from packages.core_v3.paper.instrument import base_quantity, parse_instrument, validate_price
from packages.core_v3.research.state_machine import JsonValue

from .test_execution_support import capture, row


@pytest.mark.parametrize("asset,expected", [("BTC", "0.0225"), ("ETH", "0.225")])
def test_fractional_contracts_use_actual_contract_value(asset: str, expected: str) -> None:
    _, known, uri, _ = capture(asset)
    instrument = parse_instrument(
        row(asset),
        symbol=f"{asset}-USDT-PERP",
        known_at=known,
        artifact_observation_id="a" * 64,
        source_uri=uri,
    )
    assert base_quantity(instrument, "2.25") == expected
    assert instrument.raw["baseCcy"] == instrument.raw["quoteCcy"] == ""


@pytest.mark.parametrize(
    "changes",
    [
        {"ctMult": ""},
        {"ctMult": "2"},
        {"ctValCcy": "USDT"},
        {"state": "suspend"},
        {"ctType": "inverse"},
        {"instId": "ETH-USDT-SWAP"},
        {"lotSz": "0"},
        {"ctVal": "NaN"},
        {"tickSz": True},
        {"minSz": "Infinity"},
    ],
)
def test_unknown_or_unsupported_units_have_no_default(changes: dict[str, JsonValue]) -> None:
    _, known, uri, _ = capture()
    with pytest.raises(ValueError):
        parse_instrument(
            {**row(), **changes},
            symbol="BTC-USDT-PERP",
            known_at=known,
            artifact_observation_id="a" * 64,
            source_uri=uri,
        )


@pytest.mark.parametrize("quantity", ["0.005", "0.015", "NaN", "0", "-1", True, 0.01])
def test_quantities_are_exact_positive_contract_lots(quantity: object) -> None:
    _, known, uri, _ = capture()
    spec = parse_instrument(
        row(),
        symbol="BTC-USDT-PERP",
        known_at=known,
        artifact_observation_id="a" * 64,
        source_uri=uri,
    )
    with pytest.raises(ValueError):
        base_quantity(spec, quantity)


def test_price_validation_preserves_user_string_without_rounding() -> None:
    _, known, uri, _ = capture()
    spec = parse_instrument(
        row(),
        symbol="BTC-USDT-PERP",
        known_at=known,
        artifact_observation_id="a" * 64,
        source_uri=uri,
    )
    assert validate_price(spec, "100.10") == "100.10"
    with pytest.raises(ValueError):
        validate_price(spec, "100.15")
