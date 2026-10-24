"""内部成交事实投影，不写库也不授予交易许可。"""

from datetime import datetime

from packages.core_v3.paper.execution_models import PaperBar
from packages.core_v3.paper.fill_records import PaperFill
from packages.core_v3.paper.models import digest
from packages.core_v3.paper.order_models import PaperOrder


def make_fill(
    order: PaperOrder,
    bar: PaperBar,
    *,
    candidate_id: str,
    price: str,
    rule: str,
    ledger_sequence: int,
    quantity: str,
    fee: str,
    now: datetime,
    realized_pnl: str,
    released_cost_basis: str,
) -> PaperFill:
    command, frozen = order.frozen.command, order.frozen
    fill_id = digest(
        {
            "order_id": order.order_id,
            "observation_id": bar.artifact_observation_id,
            "purpose": "reduce" if command.reduce_only else "open",
        }
    )
    return PaperFill(
        fill_id=fill_id,
        candidate_id=candidate_id,
        account_id=command.account_id,
        order_id=order.order_id,
        position_id=frozen.position_id,
        ledger_sequence=ledger_sequence,
        symbol=bar.symbol,
        side=command.side,
        reduce_only=command.reduce_only,
        quantity_contracts=order.event.state.remaining_contracts,
        quantity_base=quantity,
        price=price,
        fee=fee,
        realized_pnl=realized_pnl,
        released_cost_basis=released_cost_basis,
        effective_at=bar.close_at,
        recorded_at=now,
        bar_known_at=bar.known_at,
        bar_observation_id=bar.artifact_observation_id,
        instrument_observation_id=command.instrument_observation_id,
        policy_observation_id=command.policy_observation_id,
        policy_sha256=frozen.policy.sha256,
        rule=rule,
    )
