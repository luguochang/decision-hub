"""保护规则、时钟、bar与合约关联均合成，不计真实交易。"""

from datetime import timedelta

from packages.core_v3.paper.execution_models import InstrumentSpec
from packages.core_v3.paper.instrument import parse_instrument
from packages.core_v3.paper.protection_models import ProtectionRules

from .test_execution_support import AT, row


def instrument() -> InstrumentSpec:
    return parse_instrument(
        row(),
        symbol="BTC-USDT-PERP",
        known_at=AT - timedelta(minutes=1),
        artifact_observation_id="c" * 64,
        source_uri="https://www.okx.com/api/v5/public/instruments?instType=SWAP",
    )


def rules(**changes: object) -> ProtectionRules:
    return ProtectionRules.model_validate(
        {
            "protection_id": "11111111-1111-4111-8111-111111111111",
            "position_id": "synthetic:position",
            "revision": 1,
            "symbol": "BTC-USDT-PERP",
            "side": "long",
            "entry_price": "100",
            "stop_price": "95",
            "take_profit_price": "105",
            "invalidation_price": None,
            "invalidation_operator": None,
            "invalidate_at": None,
            "unsupported_invalidations": (),
            "configured_at": AT - timedelta(seconds=1),
            "activation_at": AT,
            "held_expires_at": AT + timedelta(hours=4),
            "exit_order_valid_until": AT + timedelta(hours=5),
            "instrument_observation_id": "c" * 64,
            "rule_observation_id": "d" * 64,
            **changes,
        }
    )
