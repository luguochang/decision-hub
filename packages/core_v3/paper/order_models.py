"""用户PAPER确认与不可变订单版本，候选触价不代表下单许可。"""

from datetime import datetime
from decimal import localcontext
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from packages.core_v3.paper.execution_models import ExecutionModel, PaperBar, VerifiedInstrument
from packages.core_v3.paper.execution_policy import PaperExecutionPolicy
from packages.core_v3.paper.models import (
    PAPER_CONTEXT,
    NonnegativeText,
    PositiveText,
    Sha256,
    number,
    utc,
)

type OrderStatus = Literal["queued", "triggered", "filled", "cancelled", "expired", "rejected"]


def uuid_text(value: str) -> str:
    if str(UUID(value)) != value:
        raise ValueError("订单与命令ID必须是规范UUID。")
    return value


class ConfirmPaperOrder(ExecutionModel):
    order_id: str
    command_id: str
    account_id: str
    report_id: str
    plan_sha256: Sha256
    side: Literal["long", "short"]
    kind: Literal["market", "limit", "stop_market", "take_profit_market"]
    requested_contracts: PositiveText
    quantity_unit: Literal["contracts"] = "contracts"
    leverage: PositiveText
    paper_confirmed: Literal[True]
    reduce_only: bool
    position_id: str | None
    limit_price: PositiveText | None
    trigger_price: PositiveText | None
    trigger_operator: Literal["ge", "le"] | None
    expires_at: datetime
    instrument_observation_id: Sha256
    policy_observation_id: Sha256
    reference_observation_id: Sha256
    mark_observation_ids: dict[str, Sha256]
    oco_group_id: str | None

    @field_validator("order_id", "command_id")
    @classmethod
    def identifiers(cls, value: str) -> str:
        return uuid_text(value)

    @field_validator("paper_confirmed", mode="before")
    @classmethod
    def explicit_paper_confirmation(cls, value: object) -> Literal[True]:
        if type(value) is not bool or value is not True:
            raise ValueError("必须独立明确确认PAPER模拟，不能把触价或数字当许可。")
        return True

    @model_validator(mode="after")
    def shape(self) -> Self:
        conditional = self.kind in {"stop_market", "take_profit_market"}
        if (
            self.reduce_only != (self.position_id is not None)
            or (self.kind == "limit") != (self.limit_price is not None)
            or conditional != (self.trigger_price is not None)
            or conditional != (self.trigger_operator is not None)
            or (self.oco_group_id is not None and (not self.reduce_only or not conditional))
        ):
            raise ValueError("开减仓归属、限价或条件市价字段不一致。")
        return self


class FrozenOrder(ExecutionModel):
    command: ConfirmPaperOrder
    confirmed_at: datetime
    position_id: str
    instrument: VerifiedInstrument
    policy: PaperExecutionPolicy
    reference: PaperBar

    @field_validator("confirmed_at")
    @classmethod
    def confirmation_clock(cls, value: datetime) -> datetime:
        return utc(value)


class OrderState(ExecutionModel):
    order_id: str
    version: int = Field(ge=1)
    status: OrderStatus
    requested_contracts: PositiveText
    filled_contracts: NonnegativeText
    remaining_contracts: NonnegativeText
    reserved: NonnegativeText
    triggered_at: datetime | None
    cursor_close_at: datetime | None

    @model_validator(mode="after")
    def quantities(self) -> Self:
        with localcontext(PAPER_CONTEXT):
            if number(self.filled_contracts) + number(self.remaining_contracts) != number(
                self.requested_contracts
            ):
                raise ValueError("订单已成与剩余张数必须等于明确请求量。")
        if self.status == "filled" and number(self.remaining_contracts) != 0:
            raise ValueError("成交状态不能保留未成交数量。")
        if (
            self.status in {"filled", "cancelled", "expired", "rejected"}
            and number(self.reserved) != 0
        ):
            raise ValueError("终态必须释放该单资金预留。")
        return self


class OrderEvent(ExecutionModel):
    order_id: str
    sequence: int = Field(ge=0)
    operation_id: str
    kind: Literal[
        "confirmed", "observed", "triggered", "filled", "cancelled", "expired", "rejected"
    ]
    ledger_sequence: int = Field(ge=0)
    recorded_at: datetime
    state: OrderState
    observation_id: Sha256 | None
    reason: str
    previous_hash: Sha256
    entry_hash: Sha256


class PaperOrder(ExecutionModel):
    frozen: FrozenOrder
    event: OrderEvent

    @property
    def order_id(self) -> str:
        return self.frozen.command.order_id

    @property
    def status(self) -> OrderStatus:
        return self.event.state.status

    @property
    def reserved(self) -> str:
        return self.event.state.reserved

    @property
    def version(self) -> int:
        return self.event.state.version
