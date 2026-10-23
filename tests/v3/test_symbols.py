"""产品符号只在 OKX 边界转换，避免把平台标识带入领域存储。"""

import pytest

from packages.core_v3 import symbols


@pytest.mark.parametrize(
    ("symbol", "expected"),
    [("BTC-USDT-PERP", "BTC-USDT-SWAP"), ("ETH-USDT-PERP", "ETH-USDT-SWAP")],
)
def test_supported_product_symbol_maps_to_okx(symbol: str, expected: str) -> None:
    assert symbols.to_okx_inst_id(symbol) == expected


@pytest.mark.parametrize("symbol", ["BTC", "BTC-USDT-SWAP", "SOL-USDT-PERP", ""])
def test_unsupported_symbol_is_not_silently_reinterpreted(symbol: str) -> None:
    with pytest.raises(ValueError):
        symbols.to_okx_inst_id(symbol)
