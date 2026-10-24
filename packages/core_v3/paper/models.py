"""PAPER 数值只在明确单位的十进制边界运算，不使用进程全局精度。"""

import hashlib
import json
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Context, Decimal, DecimalException, localcontext
from typing import Annotated, Literal, cast

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
)

PAPER_CONTEXT = Context(prec=50, rounding=ROUND_HALF_EVEN)
EMPTY_HASH = hashlib.sha256(b"").hexdigest()
type Symbol = Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
type BaseCurrency = Literal["BTC", "ETH"]
type Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


def canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def digest(value: object) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("PAPER 时点必须携带时区。")
    return value.astimezone(UTC)


def number(value: str) -> Decimal:
    if type(value) is not str:
        raise ValueError("PAPER 金额、数量和价格必须使用十进制字符串。")
    try:
        result = Decimal(value)
    except DecimalException as error:
        raise ValueError("PAPER 数值必须是有限十进制字符串。") from error
    if not result.is_finite():
        raise ValueError("PAPER 数值必须是有限十进制字符串。")
    return result


def decimal_text(value: Decimal) -> str:
    with localcontext(PAPER_CONTEXT):
        return "0" if value == 0 else format(value.normalize(), "f")


def finite_text(value: str) -> str:
    number(value)
    return value


def positive_text(value: str) -> str:
    if number(value) <= 0:
        raise ValueError("PAPER 价格、杠杆与所需保证金必须为正。")
    return value


def nonnegative_text(value: str) -> str:
    if number(value) < 0:
        raise ValueError("PAPER 保留保证金及累计手续费不能为负。")
    return value


type DecimalText = Annotated[str, AfterValidator(finite_text)]
type PositiveText = Annotated[str, AfterValidator(positive_text)]
type NonnegativeText = Annotated[str, AfterValidator(nonnegative_text)]


class PaperModel(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)

    @field_validator(
        "schema_version",
        "version",
        "sequence",
        "ledger_sequence",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def exact_integer(cls, value: object) -> int:
        if type(value) is not int:
            raise ValueError("PAPER 版本和序号不能用布尔或浮点数替代。")
        return value

    @field_validator(
        "created_at",
        "recorded_at",
        "opened_at",
        "closed_at",
        "event_time",
        "known_at",
        "as_of",
        "ledger_recorded_at",
        check_fields=False,
    )
    @classmethod
    def utc_time(cls, value: datetime | None) -> datetime | None:
        return None if value is None else utc(value)

    @field_validator(
        "account_id",
        "position_id",
        "creation_command_id",
        "operation_id",
        "opening_order_id",
        "opening_fill_id",
        "report_id",
        "source_id",
        "instrument_observation_id",
        "artifact_observation_id",
        check_fields=False,
    )
    @classmethod
    def nonempty_identity(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.strip() or value != value.strip():
            raise ValueError("PAPER 标识不能为空或包含首尾空白。")
        return value


class AccountIdentity(PaperModel):
    schema_version: Literal[1] = 1
    account_id: str
    currency: Literal["USDT"]
    initial_balance: Literal["10000"]
    created_at: datetime
    creation_command_id: str
    creation_payload_sha256: Sha256


class PaperAccount(AccountIdentity):
    wallet_balance: DecimalText
    order_margin: NonnegativeText
    ledger_sequence: int = Field(ge=0)
    ledger_hash: Sha256
    ledger_recorded_at: datetime | None = None

    @model_serializer(mode="wrap")
    def genesis_bytes(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        data = cast(dict[str, object], handler(self))
        if self.ledger_recorded_at is None:
            data.pop("ledger_recorded_at", None)
        return data


def creation_payload(account_id: str, command_id: str) -> dict[str, str]:
    return {
        "account_id": account_id,
        "command_id": command_id,
        "currency": "USDT",
        "initial_balance": "10000",
    }
