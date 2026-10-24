"""持仓数量明确为基础资产；合约张数必须先由真实 instrument 转换。"""

from datetime import datetime
from decimal import localcontext
from typing import Literal, Self, cast

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from packages.core_v3.paper.models import (
    PAPER_CONTEXT,
    BaseCurrency,
    DecimalText,
    NonnegativeText,
    PaperModel,
    PositiveText,
    Sha256,
    Symbol,
    number,
)


class PaperPosition(PaperModel):
    schema_version: Literal[1, 2] = 1
    account_id: str
    position_id: str
    version: int = Field(ge=1)
    ledger_sequence: int = Field(ge=0)
    symbol: Symbol
    side: Literal["long", "short"]
    quantity_base: NonnegativeText
    quantity_currency: BaseCurrency
    quantity_unit: Literal["base_asset"]
    entry_price: PositiveText
    initial_margin: NonnegativeText
    leverage: PositiveText
    realized_pnl: DecimalText
    fees_paid: NonnegativeText
    funding_net: DecimalText
    status: Literal["open", "closed"]
    opened_at: datetime
    recorded_at: datetime
    closed_at: datetime | None
    opening_order_id: str
    opening_fill_id: str
    report_id: str
    plan_sha256: Sha256
    instrument_observation_id: str
    quote_cost_basis: NonnegativeText | None = None

    @model_serializer(mode="wrap")
    def legacy_bytes(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        data = cast(dict[str, object], handler(self))
        if self.schema_version == 1:
            data.pop("quote_cost_basis", None)
        return data

    @model_validator(mode="after")
    def units_and_state(self) -> Self:
        if self.quantity_currency != self.symbol.split("-", 1)[0]:
            raise ValueError("持仓基础资产单位与交易标的不一致。")
        if self.recorded_at < self.opened_at:
            raise ValueError("持仓状态不能早于开仓。")
        quantity, margin = number(self.quantity_base), number(self.initial_margin)
        if (self.schema_version == 2) != (self.quote_cost_basis is not None):
            raise ValueError("新持仓版本必须保留独立quote成本，旧版本不能增添新字段。")
        if self.status == "open":
            if quantity <= 0 or self.closed_at is not None:
                raise ValueError("未平仓状态必须有正数量且没有平仓时点。")
            with localcontext(PAPER_CONTEXT):
                cost = (
                    quantity * number(self.entry_price)
                    if self.quote_cost_basis is None
                    else number(self.quote_cost_basis)
                )
                if cost / number(self.leverage) != margin:
                    raise ValueError("线性合约入场名义、保证金和杠杆不一致。")
        elif (
            quantity != 0
            or margin != 0
            or self.closed_at is None
            or not self.opened_at <= self.closed_at <= self.recorded_at
            or (self.quote_cost_basis is not None and number(self.quote_cost_basis) != 0)
        ):
            raise ValueError("已平仓状态必须释放数量和保证金并保留正确的退出时点。")
        return self


class PositionMark(PaperModel):
    schema_version: Literal[1] = 1
    symbol: Symbol
    quantity_currency: BaseCurrency
    price: PositiveText
    price_unit: Literal["USDT_per_base_asset"]
    event_time: datetime
    known_at: datetime
    source_id: str
    artifact_observation_id: str

    @model_validator(mode="after")
    def market_identity(self) -> Self:
        if (
            self.quantity_currency != self.symbol.split("-", 1)[0]
            or self.event_time > self.known_at
        ):
            raise ValueError("估值行情单位不匹配或该行情尚未发生。")
        return self
