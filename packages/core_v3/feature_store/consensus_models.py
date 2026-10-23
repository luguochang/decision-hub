"""经济学家共识的来源、单位和观察时点契约；不提供未知统计量的替代值。"""

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from packages.core_v3.errors import CoreError, ErrorCode

MACRO_SYMBOL = "MACRO:US"
FEATURE_TYPE = "economic_consensus"
TE_ORIGIN = "https://api.tradingeconomics.com"
type EconomicFamily = Literal["CPI", "PCE", "FOMC", "NFP", "GDP"]
type ReportedUnit = Literal["", "%", "K", "M", "B", "bps"]


def failure(reason: str, **context: object) -> CoreError:
    return CoreError(
        ErrorCode.FEATURE_NOT_FOUND,
        "经济数据共识不可用，不能以其他预测或前值替代。",
        reason=reason,
        **context,
    )


def canonical(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("观察时点必须携带时区。")
    return value.astimezone(UTC)


class ConsensusModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class MetricSpec(ConsensusModel):
    metric_id: str = Field(min_length=1, max_length=120)
    family: EconomicFamily
    country: Literal["United States"]
    ticker: str = Field(min_length=1, max_length=120)
    category: str = Field(min_length=1, max_length=160)
    event: str = Field(min_length=1, max_length=200)
    unit: ReportedUnit

    @field_validator("metric_id", "ticker", "category", "event")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if value != value.strip() or not value.isprintable():
            raise ValueError("指标绑定必须使用明确的提供方原文。")
        return value


class ConsensusQuery(ConsensusModel):
    start: date
    end: date
    metrics: tuple[MetricSpec, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def valid_range(self) -> Self:
        if self.end < self.start:
            raise ValueError("共识查询日期区间倒置。")
        if len({m.metric_id for m in self.metrics}) != len(self.metrics):
            raise ValueError("共识查询的指标身份不得重复。")
        if len({m.ticker for m in self.metrics}) != len(self.metrics):
            raise ValueError("同一提供方指标不能声明为两个独立指标。")
        return self


class ReportedValue(ConsensusModel):
    raw: str
    value: str
    unit: ReportedUnit
    multiplier: Literal["1", "1000", "1000000", "1000000000"]

    @property
    def base_value(self) -> Decimal:
        # 构造十进制指数而非做受调用方 Decimal context 影响的乘法。
        return Decimal(f"{self.value}E{len(self.multiplier) - 1}")


class EconomicConsensusObservation(ConsensusModel):
    schema_version: Literal[1] = 1
    provider: Literal["trading_economics"] = "trading_economics"
    event_id: str = Field(min_length=1, max_length=120)
    metric: MetricSpec
    reference: str = Field(min_length=1, max_length=160)
    reference_date: str | None
    scheduled_at: datetime
    schedule_precision: Literal["exact", "estimated"]
    known_at: datetime
    provider_updated_raw: str | None
    provider_updated_at: None = None
    consensus: ReportedValue | None
    actual: ReportedValue | None
    previous: ReportedValue | None
    revised: ReportedValue | None
    te_forecast: ReportedValue | None
    consensus_method: Literal["provider_consensus"] = "provider_consensus"
    median: None = None
    analyst_count: None = None
    distribution: None = None
    seasonal_adjustment: Literal["SA", "NSA", "unknown"]
    release_stage: Literal["advance", "preliminary", "second", "final", "unknown"]
    release_source: str
    release_source_url: str
    source_id: str
    source_uri: str
    artifact_observation_id: str = Field(pattern="^[0-9a-f]{64}$")
    row_index: int = Field(ge=0)
    row_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    historical_vintage_verified: Literal[False] = False

    @field_validator("schema_version", "row_index", mode="before")
    @classmethod
    def exact_int(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("版本与原件行号必须为整数。")
        return value

    @field_validator("historical_vintage_verified", mode="before")
    @classmethod
    def exact_false(cls, value: object) -> object:
        if value is not False:
            raise ValueError("当前适配器没有证明历史 vintage。")
        return value

    @field_validator("known_at", "scheduled_at")
    @classmethod
    def aware_utc(cls, value: datetime) -> datetime:
        return utc(value)

    @field_validator("source_uri")
    @classmethod
    def official_uri(cls, value: str) -> str:
        parts = urlsplit(value)
        if (parts.scheme, parts.netloc) != ("https", "api.tradingeconomics.com"):
            raise ValueError("共识接口必须来自官方 HTTPS 来源。")
        if parts.username or parts.password or parts.fragment or parts.query:
            raise ValueError("来源地址不得携带凭据或非规范查询。")
        if not parts.path.startswith("/calendar"):
            raise ValueError("共识原件必须绑定经济日历接口。")
        return value

    @field_validator("release_source_url")
    @classmethod
    def public_release_uri(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueError("发布机构来源必须为 HTTP(S) 地址。")
        if parts.username or parts.password:
            raise ValueError("发布机构地址不得携带凭据。")
        return value


class ConsensusCollection(ConsensusModel):
    observations: tuple[EconomicConsensusObservation, ...]
    written_count: int = Field(ge=0)
    missing_metric_ids: tuple[str, ...]
    known_at: datetime
    response_sha256: str = Field(pattern="^[0-9a-f]{64}$")
