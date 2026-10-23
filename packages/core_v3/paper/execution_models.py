"""纯执行输入与候选；模型校验不替代完整来源原件，也不写入成交。"""

from datetime import UTC, datetime, timedelta
from typing import Literal, Self, cast

from pydantic import Field, field_validator, model_validator

from packages.core_v3.paper.models import (
    BaseCurrency,
    DecimalText,
    NonnegativeText,
    PaperModel,
    PositiveText,
    Sha256,
    Symbol,
    canonical_bytes,
    number,
    utc,
)
from packages.core_v3.research.state_machine import JsonValue

type TradeAction = Literal["buy", "sell"]
type PositionSide = Literal["long", "short"]


class ExecutionModel(PaperModel):
    @field_validator(
        "open_at",
        "activation_at",
        "expires_at",
        "triggered_at",
        "cursor_close_at",
        "effective_at",
        "configured_at",
        check_fields=False,
    )
    @classmethod
    def execution_clock(cls, value: datetime | None) -> datetime | None:
        return None if value is None else utc(value)


class InstrumentSpec(ExecutionModel):
    symbol: Symbol
    known_at: datetime
    artifact_observation_id: Sha256
    source_uri: str
    raw: dict[str, JsonValue]

    @model_validator(mode="after")
    def linear_units(self) -> Self:
        canonical_bytes(self.raw)
        base = self.symbol.split("-", 1)[0]
        expected = {
            "instType": "SWAP",
            "instId": self.symbol.replace("PERP", "SWAP"),
            "uly": f"{base}-USDT",
            "ctType": "linear",
            "settleCcy": "USDT",
            "ctValCcy": base,
            "state": "live",
        }
        if any(self.raw.get(key) != value for key, value in expected.items()):
            raise ValueError("只支持原件证明的对应基础币/USDT线性、交易中合约。")
        for key in ("ctVal", "ctMult", "tickSz", "lotSz", "minSz"):
            value = self.raw.get(key)
            if not isinstance(value, str) or number(value) <= 0:
                raise ValueError("合约乘数、面值、最小数量和步长不能缺失或采用默认值。")
        if number(cast(str, self.raw["ctMult"])) != 1:
            raise ValueError("首版只支持明确ctMult=1的合约。")
        return self

    @property
    def base_currency(self) -> BaseCurrency:
        return cast(BaseCurrency, self.symbol.split("-", 1)[0])

    @property
    def contract_value(self) -> str:
        return cast(str, self.raw["ctVal"])

    @property
    def tick_size(self) -> str:
        return cast(str, self.raw["tickSz"])

    @property
    def lot_size(self) -> str:
        return cast(str, self.raw["lotSz"])

    @property
    def minimum_contracts(self) -> str:
        return cast(str, self.raw["minSz"])


class VerifiedInstrument(PaperModel):
    instrument: InstrumentSpec
    response_sha256: Sha256
    row_sha256: Sha256
    row_index: int = Field(ge=0, strict=True)
    source_id: str


class PaperBar(ExecutionModel):
    symbol: Symbol
    open_at: datetime
    known_at: datetime
    source_id: str
    artifact_observation_id: Sha256
    raw: tuple[str, ...]

    @property
    def close_at(self) -> datetime:
        return self.open_at + timedelta(minutes=1)

    @model_validator(mode="after")
    def completed_original(self) -> Self:
        raw = self.raw
        if len(raw) != 9 or not raw[0].isascii() or not raw[0].isdigit() or raw[8] != "1":
            raise ValueError("PAPER bar须保留完整九字段确认原文。")
        epoch = datetime(1970, 1, 1, tzinfo=UTC)
        if (
            self.open_at != epoch + timedelta(milliseconds=int(raw[0]))
            or self.open_at.second
            or self.open_at.microsecond
            or self.close_at > self.known_at
        ):
            raise ValueError("PAPER只接受真实收取时已经完成、UTC分钟对齐的bar。")
        opened, high, low, closed = (number(value) for value in raw[1:5])
        if not 0 < low <= min(opened, closed) <= max(opened, closed) <= high:
            raise ValueError("PAPER OHLC原文价位关系无效。")
        if any(number(value) < 0 for value in raw[5:8]):
            raise ValueError("PAPER bar成交量不能为负。")
        return self


class PaperOrderTerms(ExecutionModel):
    order_id: str = Field(min_length=1)
    symbol: Symbol
    action: TradeAction
    kind: Literal["market", "limit", "stop_market", "take_profit_market"]
    quantity_contracts: PositiveText
    quantity_unit: Literal["contracts"] = "contracts"
    activation_at: datetime
    expires_at: datetime
    limit_price: PositiveText | None
    trigger_price: PositiveText | None
    trigger_operator: Literal["ge", "le"] | None
    triggered_at: datetime | None
    cursor_close_at: datetime | None

    @model_validator(mode="after")
    def order_shape(self) -> Self:
        if self.expires_at <= self.activation_at:
            raise ValueError("订单到期必须晚于激活。")
        if (self.kind == "limit") != (self.limit_price is not None):
            raise ValueError("仅限价单提供明确限价。")
        conditional = self.kind in {"stop_market", "take_profit_market"}
        if (
            conditional != (self.trigger_price is not None)
            or conditional != (self.trigger_operator is not None)
            or (not conditional and self.triggered_at is not None)
        ):
            raise ValueError("条件市价单必须提供阈值和方向，不能冒用已触发状态。")
        if self.triggered_at is not None and self.triggered_at < self.activation_at:
            raise ValueError("触发收取时钟不能早于订单激活。")
        return self


class BarDecision(ExecutionModel):
    action: Literal["wait", "trigger", "fill"]
    price: PositiveText | None
    quantity_contracts: PositiveText
    effective_at: datetime | None
    triggered_at: datetime | None
    reason: str
    bar_observation_id: Sha256
    policy_sha256: Sha256
    basis: Literal["paper_bar_policy_not_exchange_fill"] = "paper_bar_policy_not_exchange_fill"
    liquidity_model: Literal["unmeasured_full_remaining_size"] = "unmeasured_full_remaining_size"
    apply_requires_original_verification: Literal[True] = True

    @field_validator("apply_requires_original_verification", mode="before")
    @classmethod
    def exact_verification_flag(cls, value: object) -> Literal[True]:
        if type(value) is not bool or value is not True:
            raise ValueError("纯候选必须精确标记仍需原件核验，不能用数字替代。")
        return True

    @model_validator(mode="after")
    def decision_shape(self) -> Self:
        fill = self.action == "fill"
        if (
            fill != (self.price is not None)
            or fill != (self.effective_at is not None)
            or (self.action == "trigger") != (self.triggered_at is not None)
        ):
            raise ValueError("纯成交候选须有价格和时钟，触发本身不能冒充成交。")
        return self


class OcoResolution(PaperModel):
    choice: Literal["stop", "take_profit"] | None
    ambiguous: bool
    policy: Literal["stop_first_unordered_ohlc"] = "stop_first_unordered_ohlc"


class CostBasisAllocation(PaperModel):
    reduced_quantity: PositiveText
    remaining_quantity: NonnegativeText
    released_cost: NonnegativeText
    remaining_cost: NonnegativeText
    realized_pnl: DecimalText
