"""严格保存监控定义；条件类型不代表本模块已经实现谓词计算。"""

import hashlib
import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from packages.core_v3.forecast.plan_models import PlanInvalidation, PriceTimeTrigger
from packages.core_v3.horizons import Horizon
from packages.core_v3.reporting.report_models import PublicationIdentity
from packages.core_v3.reporting.storage import StoredReport

type Symbol = Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
type Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
type ProfileId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")]


def canonical(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def uuid_text(value: str) -> str:
    if str(UUID(value)) != value:
        raise ValueError("监控与命令ID须为规范UUID。")
    return value


def number(value: str, *, positive: bool = False) -> str:
    if not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", value):
        raise ValueError("条件数值须为有限十进制原文。")
    parsed = Decimal(value)
    if not parsed.is_finite() or (positive and parsed <= 0):
        raise ValueError("价格须为有限正数。")
    return value


class MonitorModel(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)

    @field_validator(
        "at",
        "created_at",
        "known_at",
        "event_at",
        "checked_at",
        "tick_at",
        "recorded_at",
        check_fields=False,
    )
    @classmethod
    def utc_clock(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("监控时钟须携带时区。")
        return value.astimezone(UTC)

    @field_validator(
        "schema_version",
        "interval_seconds",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def exact_integer(cls, value: object) -> int:
        if type(value) is not int:
            raise ValueError("监控整数不能用布尔或浮点数替代。")
        return value

    @field_validator("monitor_id", "command_id", check_fields=False)
    @classmethod
    def uuid_id(cls, value: str) -> str:
        return uuid_text(value)


class PriceThreshold(MonitorModel):
    kind: Literal["price_threshold"]
    operator: Literal["lt", "le", "gt", "ge"]
    threshold: str
    basis: Literal["completed_1m_close"] = "completed_1m_close"

    @field_validator("threshold")
    @classmethod
    def valid_price(cls, value: str) -> str:
        return number(value, positive=True)


class PriceCrossing(MonitorModel):
    kind: Literal["price_crossing"]
    direction: Literal["below", "above"]
    threshold: str
    basis: Literal["completed_1m_close"] = "completed_1m_close"

    @field_validator("threshold")
    @classmethod
    def valid_price(cls, value: str) -> str:
        return number(value, positive=True)


class PriceRange(MonitorModel):
    kind: Literal["price_range"]
    lower: str
    upper: str
    lower_inclusive: bool = True
    upper_inclusive: bool = True
    basis: Literal["completed_1m_close"] = "completed_1m_close"

    @field_validator("lower", "upper")
    @classmethod
    def valid_price(cls, value: str) -> str:
        return number(value, positive=True)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if Decimal(self.lower) >= Decimal(self.upper):
            raise ValueError("监控区间下界须严格小于上界。")
        return self


class TimeReached(MonitorModel):
    kind: Literal["time_reached"]
    at: datetime


class MetricThreshold(MonitorModel):
    kind: Literal["metric_threshold"]
    metric: Literal["indicative_funding_rate", "open_interest"]
    operator: Literal["lt", "le", "gt", "ge"]
    threshold: str

    @field_validator("threshold")
    @classmethod
    def finite_value(cls, value: str) -> str:
        return number(value)


class EventPhase(MonitorModel):
    kind: Literal["event_phase"]
    event_id: ProfileId
    pack_id: ProfileId
    family: Literal["CPI", "PCE", "NFP", "FOMC", "GDP"]
    phase: ProfileId


class PlanTrigger(MonitorModel):
    kind: Literal["plan_trigger"]
    side: Literal["long", "short"]
    trigger: PriceTimeTrigger

    @model_validator(mode="after")
    def valid_range(self) -> Self:
        value = self.trigger
        number(value.lower_price, positive=True)
        number(value.upper_price, positive=True)
        if (
            Decimal(value.lower_price) >= Decimal(value.upper_price)
            or value.valid_from >= value.expires_at
        ):
            raise ValueError("方案触发区间或时钟无效。")
        return self


class PlanInvalidationCondition(MonitorModel):
    kind: Literal["plan_invalidation"]
    side: Literal["long", "short"]
    invalidation: PlanInvalidation

    @model_validator(mode="after")
    def valid_price(self) -> Self:
        number(self.invalidation.stop_price, positive=True)
        return self


type Condition = Annotated[
    PriceThreshold
    | PriceCrossing
    | PriceRange
    | TimeReached
    | MetricThreshold
    | EventPhase
    | PlanTrigger
    | PlanInvalidationCondition,
    Field(discriminator="kind"),
]


class ReportReference(MonitorModel):
    report_id: str = Field(pattern=r"^report-[0-9a-f]{64}$")
    identity: PublicationIdentity
    snapshot_sha256: Digest
    file_sha256: Digest

    @model_validator(mode="after")
    def bound_id(self) -> Self:
        if self.report_id != self.identity.report_id:
            raise ValueError("监控报告ID与发布身份不符。")
        return self

    @classmethod
    def from_report(cls, report: StoredReport) -> Self:
        return cls(
            report_id=report.record.report_id,
            identity=report.record.identity,
            snapshot_sha256=report.record.snapshot_sha256,
            file_sha256=report.record.file_sha256,
        )


class NotificationTarget(MonitorModel):
    channel: Literal["webhook", "email", "telegram"]
    profile_id: ProfileId
    profile_revision: int = Field(ge=1)


class MonitorSpec(MonitorModel):
    schema_version: Literal[1] = 1
    label: str = Field(min_length=1, max_length=200)
    origin: Literal["manual_price", "manual_time", "metric", "event", "report_plan"]
    symbol: Symbol
    horizon: Horizon
    condition: Condition
    source_report: ReportReference | None = None
    expires_at: datetime | None = None
    enabled: bool = True
    interval_seconds: Literal[60] = 60
    notifications: tuple[NotificationTarget, ...] = ()
    create_followup: bool = False

    @field_validator("expires_at")
    @classmethod
    def expiry_clock(cls, value: datetime | None) -> datetime | None:
        return None if value is None else cls.utc_clock(value)

    @model_validator(mode="after")
    def origin_and_source(self) -> Self:
        groups = {
            "manual_price": {"price_threshold", "price_crossing", "price_range"},
            "manual_time": {"time_reached"},
            "metric": {"metric_threshold"},
            "event": {"event_phase"},
            "report_plan": {"plan_trigger", "plan_invalidation"},
        }
        if not self.label.strip() or self.condition.kind not in groups[self.origin]:
            raise ValueError("条件类型与监控来源不符。")
        if self.origin == "report_plan" and self.source_report is None:
            raise ValueError("方案触发与失效监控必须绑定真实发布报告。")
        if self.source_report is not None and (
            self.source_report.identity.symbol,
            self.source_report.identity.horizon,
        ) != (self.symbol, self.horizon):
            raise ValueError("监控与报告的资产和期限须一致。")
        keys = [
            (item.channel, item.profile_id, item.profile_revision) for item in self.notifications
        ]
        if len(set(keys)) != len(keys):
            raise ValueError("通知配置引用不能重复。")
        return self


class MonitorRevision(MonitorModel):
    monitor_id: str
    revision: int = Field(ge=1)
    generation: int = Field(ge=1)
    command_id: str
    command_sha256: Digest
    definition_sha256: Digest
    created_at: datetime
    operation: Literal["create", "revise", "disable"]
    spec: MonitorSpec

    @model_validator(mode="after")
    def definition_hash(self) -> Self:
        if self.definition_sha256 != digest(self.spec.model_dump(mode="json")):
            raise ValueError("监控定义指纹不一致。")
        return self


class MonitorView(MonitorModel):
    revision: MonitorRevision
    generation: int = Field(ge=1)
    status: Literal["active", "disabled", "triggered", "expired"]
