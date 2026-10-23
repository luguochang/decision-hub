"""隔离产品永续符号与交易所合约标识。"""

OKX_INSTRUMENTS = {"BTC-USDT-PERP": "BTC-USDT-SWAP", "ETH-USDT-PERP": "ETH-USDT-SWAP"}


def to_okx_inst_id(symbol: str) -> str:
    try:
        return OKX_INSTRUMENTS[symbol]
    except KeyError as error:
        raise ValueError(f"不支持的资产符号：{symbol}") from error
