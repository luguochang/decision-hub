"""真实公开instrument原件副本；bar、政策、确认时刻均明确合成。"""

import base64
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from packages.core_v3.forecast.plan_cost_models import initial_paper_cost_policy
from packages.core_v3.paper.execution_models import PaperBar, PaperOrderTerms
from packages.core_v3.paper.execution_policy import PaperExecutionPolicy
from packages.core_v3.research.state_machine import JsonValue

AT = datetime(2026, 1, 1, tzinfo=UTC)


def capture(asset: str = "BTC") -> tuple[bytes, datetime, str, str]:
    fixture = json.loads((Path(__file__).parent / "fixtures/instruments.json").read_bytes())
    item = next(item for item in fixture["captures"] if item["asset"] == asset)
    return (
        base64.b64decode(item["body_b64"]),
        datetime.fromisoformat(item["received_at"]),
        item["source_uri"],
        item["cassette_id"],
    )


def row(asset: str = "BTC") -> dict[str, JsonValue]:
    return cast(dict[str, JsonValue], json.loads(capture(asset)[0])["data"][0])


def policy() -> PaperExecutionPolicy:
    return PaperExecutionPolicy(
        policy_id="synthetic:execution", configured_at=AT, fee_policy=initial_paper_cost_policy(AT)
    )


def bar(
    *,
    opened: datetime = AT,
    known: datetime | None = None,
    prices: tuple[str, str, str, str] = ("100", "110", "90", "105"),
) -> PaperBar:
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    stamp = str((opened - epoch) // timedelta(milliseconds=1))
    return PaperBar(
        symbol="BTC-USDT-PERP",
        open_at=opened,
        known_at=opened + timedelta(minutes=1) if known is None else known,
        source_id="synthetic:bar",
        artifact_observation_id="b" * 64,
        raw=(stamp, *prices, "1", "1", "100", "1"),
    )


def order(**changes: object) -> PaperOrderTerms:
    return PaperOrderTerms.model_validate(
        {
            "order_id": "synthetic:order",
            "symbol": "BTC-USDT-PERP",
            "action": "buy",
            "kind": "market",
            "quantity_contracts": "2.25",
            "activation_at": AT,
            "expires_at": AT + timedelta(hours=4),
            "limit_price": None,
            "trigger_price": None,
            "trigger_operator": None,
            "triggered_at": None,
            "cursor_close_at": None,
            **changes,
        }
    )
