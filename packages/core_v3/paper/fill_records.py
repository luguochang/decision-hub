"""成交候选和落账事实分离；只有事务执行器能将候选变成持仓。"""

from datetime import datetime
from typing import Literal

from pydantic import Field

from packages.core_v3.errors import ErrorCode
from packages.core_v3.paper.execution_models import BarDecision, ExecutionModel
from packages.core_v3.paper.models import DecimalText, NonnegativeText, PositiveText, Sha256, Symbol
from packages.core_v3.paper.order_models import PaperOrder


class FrozenFillCandidate(ExecutionModel):
    candidate_id: Sha256
    order_id: str
    account_id: str
    expected_version: int = Field(ge=1, strict=True)
    as_of: datetime
    bar_observation_id: Sha256
    open_at: datetime
    mark_observation_ids: dict[str, Sha256]
    decision: BarDecision


class PaperFill(ExecutionModel):
    fill_id: Sha256
    candidate_id: Sha256
    account_id: str
    order_id: str
    position_id: str
    ledger_sequence: int = Field(ge=1)
    symbol: Symbol
    side: Literal["long", "short"]
    reduce_only: bool
    quantity_contracts: PositiveText
    quantity_base: PositiveText
    quantity_unit: Literal["base_asset"] = "base_asset"
    price: PositiveText
    price_unit: Literal["USDT_per_base_asset"] = "USDT_per_base_asset"
    fee: NonnegativeText
    realized_pnl: DecimalText
    released_cost_basis: NonnegativeText
    effective_at: datetime
    recorded_at: datetime
    bar_known_at: datetime
    bar_observation_id: Sha256
    instrument_observation_id: Sha256
    policy_observation_id: Sha256
    policy_sha256: Sha256
    rule: str
    basis: Literal["paper_bar_policy_not_exchange_fill"] = "paper_bar_policy_not_exchange_fill"
    liquidity_model: Literal["unmeasured_full_remaining_size"] = "unmeasured_full_remaining_size"


class ExecutionResult(ExecutionModel):
    order: PaperOrder
    action: Literal["wait", "trigger", "fill", "expired", "rejected"]
    fill: PaperFill | None
    error_code: ErrorCode | None = None


class LotState(ExecutionModel):
    lot_id: Sha256
    account_id: str
    position_id: str
    version: int = Field(ge=1)
    ledger_sequence: int = Field(ge=1)
    opening_fill_id: Sha256
    opened_at: datetime
    recorded_at: datetime
    quantity_base: NonnegativeText
    quote_cost_basis: NonnegativeText
