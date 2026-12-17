"""预测市场报价是未校准市场参考，模型本身不证明事件匹配或执行许可。"""

import hashlib
import json
import math
from datetime import datetime
from decimal import Decimal, localcontext
from typing import Annotated, Literal, Self, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate_models import DECIMAL_CONTEXT, utc
from packages.core_v3.research.state_machine import JsonValue

type Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


def unavailable(reason: str) -> CoreError:
    return CoreError(ErrorCode.FEATURE_NOT_FOUND, "预测市场原件或报价当前不可用。", reason=reason)


def bad(reason: str) -> CoreError:
    return CoreError(
        ErrorCode.STAGE_TRANSITION_INVALID, "预测市场协议或来源身份不一致。", reason=reason
    )


def canonical(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def sha(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def unique(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON重复字段。")
        result[key] = value
    return result


def reject_constant(value: str) -> float:
    raise ValueError("JSON不能含非有限数。")


def finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("JSON数值必须有限。")
    return result


def decoded(body: bytes | str) -> JsonValue:
    return cast(
        JsonValue,
        json.loads(
            body, object_pairs_hook=unique, parse_constant=reject_constant, parse_float=finite_float
        ),
    )


def text(value: JsonValue) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError("身份和原文字段必须非空且规范。")
    return value


def price(value: str) -> Decimal:
    if type(value) is not str:
        raise ValueError("报价必须保留十进制原字符串。")
    result = Decimal(value)
    if not result.is_finite() or not 0 <= result <= 1:
        raise ValueError("token价格必须在0到1之间。")
    return result


def amount(value: str) -> Decimal:
    if type(value) is not str:
        raise ValueError("数量必须是明确十进制原字符串。")
    result = Decimal(value)
    if not result.is_finite() or result <= 0:
        raise ValueError("书本层数量必须为正。")
    return result


def decimal_text(value: Decimal) -> str:
    with localcontext(DECIMAL_CONTEXT):
        return "0" if value == 0 else format(value.normalize(), "f")


class AnchorModel(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)

    @field_validator("schema_version", mode="before", check_fields=False)
    @classmethod
    def integer_schema(cls, value: object) -> int:
        if type(value) is not int:
            raise ValueError("schema必须是精确整数。")
        return value

    @field_validator(
        "known_at",
        "received_at",
        "archived_at",
        "captured_at",
        "configured_at",
        "timestamp",
        "end_date",
        "updated_at",
        check_fields=False,
    )
    @classmethod
    def clocks(cls, value: datetime) -> datetime:
        return utc(value)

    @field_validator(
        "execution_authorized", "calibrated", "signal", mode="before", check_fields=False
    )
    @classmethod
    def no_permission(cls, value: object) -> Literal[False]:
        if type(value) is not bool or value is not False:
            raise ValueError("报价和未绑定比较不产生执行许可或校准证明。")
        return False


class OutcomeToken(AnchorModel):
    label: str = Field(min_length=1)
    asset_id: str = Field(pattern=r"^[0-9]+$")
    gamma_price: str

    @model_validator(mode="after")
    def exact_values(self) -> Self:
        text(self.label)
        price(self.gamma_price)
        if int(self.asset_id) <= 0:
            raise ValueError("outcome ID必须非零。")
        return self


class PolymarketMarket(AnchorModel):
    schema_version: Literal[1] = 1
    market_id: str = Field(pattern=r"^[0-9]+$")
    condition_id: str = Field(pattern=r"^0x[0-9a-fA-F]{64}$")
    version: Literal["v1", "v2"]
    question: str
    description: str
    resolution_source: str
    end_date: datetime
    updated_at: datetime
    active: bool
    closed: bool
    enable_order_book: bool
    outcomes: tuple[OutcomeToken, ...] = Field(min_length=2)

    @model_validator(mode="after")
    def unique_outcomes(self) -> Self:
        for value in (self.question, self.description, self.resolution_source):
            text(value)
        if (
            int(self.market_id) <= 0
            or len({o.label.casefold() for o in self.outcomes}) != len(self.outcomes)
            or len({o.asset_id for o in self.outcomes}) != len(self.outcomes)
        ):
            raise ValueError("市场ID、标签与资产ID必须唯一明确。")
        return self


class BookLevel(AnchorModel):
    price: str
    size: str

    @model_validator(mode="after")
    def valid_level(self) -> Self:
        price(self.price)
        amount(self.size)
        return self


class PolymarketBook(AnchorModel):
    condition_id: str
    asset_id: str
    timestamp: datetime
    bids: tuple[BookLevel, ...] = Field(min_length=1)
    asks: tuple[BookLevel, ...] = Field(min_length=1)
    best_bid: str
    best_ask: str
    bid_size: str
    ask_size: str
    midpoint: str
    spread: str

    @model_validator(mode="after")
    def derived_levels(self) -> Self:
        expected = book_values(self.bids, self.asks)
        if any(getattr(self, key) != value for key, value in expected.items()):
            raise ValueError("报价派生值必须由完整书本重算。")
        return self


def book_values(bids: tuple[BookLevel, ...], asks: tuple[BookLevel, ...]) -> dict[str, str]:
    if not bids or not asks:
        raise ValueError("双边书本不能为空。")
    best_bid = max(bids, key=lambda row: price(row.price)).price
    best_ask = min(asks, key=lambda row: price(row.price)).price
    with localcontext(DECIMAL_CONTEXT):
        bid, ask = price(best_bid), price(best_ask)
        if bid > ask:
            raise ValueError("交叉书本不能冒充有效报价。")
        return {
            "best_bid": best_bid,
            "best_ask": best_ask,
            "bid_size": decimal_text(
                sum((amount(r.size) for r in bids if price(r.price) == bid), Decimal(0))
            ),
            "ask_size": decimal_text(
                sum((amount(r.size) for r in asks if price(r.price) == ask), Decimal(0))
            ),
            "midpoint": decimal_text((bid + ask) / 2),
            "spread": decimal_text(ask - bid),
        }


class AnchorPolicy(AnchorModel):
    schema_version: Literal[1] = 1
    policy_id: str = Field(min_length=1)
    configured_at: datetime
    max_quote_age_seconds: int = Field(gt=0, strict=True)
    max_metadata_age_seconds: int = Field(gt=0, strict=True)
    max_inter_outcome_skew_seconds: int = Field(ge=0, strict=True)
    max_spread: str
    minimum_best_level_size: str

    @model_validator(mode="after")
    def limits(self) -> Self:
        text(self.policy_id)
        price(self.max_spread)
        amount(self.minimum_best_level_size)
        return self


class SourceRecord(AnchorModel):
    role: str
    asset_id: str | None
    observation_id: Digest
    content_sha256: Digest
    wire_sha256: Digest
    byte_length: int = Field(ge=0, strict=True)
    source_id: str
    source_uri: str
    media_type: str
    status_code: int = Field(ge=100, le=599, strict=True)
    sequence: int = Field(ge=0, strict=True)
    received_at: datetime
    archived_at: datetime

    @model_validator(mode="after")
    def receipt_before_archive(self) -> Self:
        if self.received_at > self.archived_at:
            raise ValueError("归档时钟不能早于响应收取。")
        return self


class CaptureManifest(AnchorModel):
    schema_version: Literal[1] = 1
    market_id: str
    cassette_id: str
    policy_observation_id: Digest
    captured_at: datetime
    sources: tuple[SourceRecord, ...]
    status: Literal["complete", "source_error", "invalid"]
    error_code: str | None
    error_reason: str | None

    @model_validator(mode="after")
    def complete_shape(self) -> Self:
        if (self.status == "complete") != (self.error_code is None and self.error_reason is None):
            raise ValueError("失败不能伪造完整快照。")
        if any(source.archived_at > self.captured_at for source in self.sources):
            raise ValueError("组合快照不能早于所有原件归档。")
        return self


class PolymarketAnchor(AnchorModel):
    schema_version: Literal[1] = 1
    market: PolymarketMarket
    books: tuple[PolymarketBook, ...]
    known_at: datetime
    snapshot_observation_id: Digest
    policy_observation_id: Digest
    status: Literal["informational"] = "informational"
    comparison_status: Literal["unbound"] = "unbound"
    clock_basis: Literal["local_system_utc_unverified"] = "local_system_utc_unverified"
    quote_basis: Literal["token_midpoint_not_physical_probability"] = (
        "token_midpoint_not_physical_probability"
    )
    calibrated: Literal[False] = False
    signal: Literal[False] = False
    execution_authorized: Literal[False] = False
