"""PAPER 费用假设与真实资金费报价分别保留来源及事前时点。"""

import hashlib
from datetime import datetime, timedelta
from decimal import Decimal, DecimalException
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator

from packages.core_v3.feature_store.funding_adapter import funding_data, funding_source_id
from packages.core_v3.forecast.base_rate_models import BaseRateModel, canonical_bytes, utc
from packages.core_v3.horizons import Horizon, horizon_hours
from packages.core_v3.research.state_machine import JsonValue

PAPER_COST_LABEL = "PAPER成本政策，非账户实测费率"


class PaperCostPolicy(BaseRateModel):
    policy_id: str = Field(min_length=1)
    version: int = Field(ge=1)
    configured_at: datetime
    taker_entry_rate: str
    taker_exit_rate: str
    source_uri: str
    basis: Literal["paper_cost_policy"] = "paper_cost_policy"
    label: Literal["PAPER成本政策，非账户实测费率"] = PAPER_COST_LABEL

    @field_validator("configured_at")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc(value)

    @field_validator("taker_entry_rate", "taker_exit_rate")
    @classmethod
    def fee_rate(cls, value: str) -> str:
        try:
            rate = Decimal(value)
        except DecimalException as error:
            raise ValueError("PAPER 费率须为有限非负十进制字符串。") from error
        if not rate.is_finite() or rate < 0:
            raise ValueError("PAPER 费率须为有限非负十进制字符串。")
        return value

    @model_validator(mode="after")
    def source(self) -> Self:
        parsed = urlsplit(self.source_uri)
        if (
            not self.policy_id.strip()
            or parsed.scheme not in ("http", "https")
            or not parsed.hostname
        ):
            raise ValueError("PAPER 成本政策须保留明确ID和来源URL。")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("成本来源不得包含认证信息。")
        return self


def initial_paper_cost_policy(configured_at: datetime) -> PaperCostPolicy:
    return PaperCostPolicy(
        policy_id="decision-hub-paper-taker",
        version=1,
        configured_at=configured_at,
        taker_entry_rate="0.0005",
        taker_exit_rate="0.0005",
        source_uri="https://www.okx.com/en-us/help/trading-fee-rules-faq",
    )


class FundingQuote(BaseRateModel):
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    known_at: datetime
    funding_rate: str
    funding_time: datetime
    next_funding_time: datetime
    source_id: str
    raw: dict[str, JsonValue]

    @field_validator("known_at", "funding_time", "next_funding_time")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc(value)

    @model_validator(mode="after")
    def original(self) -> Self:
        try:
            parsed = funding_data(self.symbol, self.raw)
        except (ValueError, KeyError, TypeError, OverflowError, DecimalException) as error:
            raise ValueError("资金费报价原件无效。") from error
        if (
            self.source_id != funding_source_id(self.symbol, self.raw)
            or self.funding_rate != parsed["funding_rate"]
            or self.funding_time.isoformat() != parsed["funding_time"]
            or self.next_funding_time.isoformat() != parsed["next_funding_time"]
        ):
            raise ValueError("资金费字段须与原件及来源摘要一致。")
        return self


class PlanCostInputs(BaseRateModel):
    run_id: str = Field(min_length=1)
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Horizon
    as_of: datetime
    target_end: datetime
    policy: PaperCostPolicy
    quote: FundingQuote

    @field_validator("as_of", "target_end")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc(value)

    @model_validator(mode="after")
    def frozen_boundary(self) -> Self:
        if (
            not self.run_id.strip()
            or self.quote.symbol != self.symbol
            or self.target_end != self.as_of + timedelta(hours=horizon_hours(self.horizon))
            or self.policy.configured_at >= self.as_of
            or self.quote.known_at >= self.as_of
        ):
            raise ValueError("成本政策及报价须在研究截止时点前已知，持有时钟须匹配期限。")
        return self

    @property
    def manifest_sha256(self) -> str:
        return hashlib.sha256(canonical_bytes(self.model_dump(mode="json"))).hexdigest()
