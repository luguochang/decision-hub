"""事件触发是独立、持久的意图，不是普通市场请求或已执行的模型研究。"""

from datetime import date, datetime, timedelta
from typing import Literal, Protocol, Self
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import Field, field_validator, model_validator

from packages.core_v3.feature_store.calendar_models import CalendarModel, Sha256
from packages.core_v3.feature_store.consensus_models import EconomicFamily, digest, utc
from packages.core_v3.horizons import Horizon, horizon_hours

type EventSymbol = Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
type TriggerStatus = Literal[
    "pending", "superseded", "armed", "unknown", "acknowledged", "skipped_late", "cancelled"
]


def logical_trigger_id(event_id: str, symbol: EventSymbol, horizon: Horizon, policy_id: str) -> str:
    return digest([event_id, symbol, horizon, policy_id])


class SourceFreshnessRule(CalendarModel):
    source_id: str = Field(min_length=1)
    source_uri: str
    coverage_start: date
    coverage_end: date
    families: tuple[EconomicFamily, ...] = Field(min_length=1)
    release_keys: tuple[str, ...] = Field(min_length=1)
    max_age_seconds: int = Field(gt=0, strict=True)

    @model_validator(mode="after")
    def explicit_scope(self) -> Self:
        if (
            self.coverage_start > self.coverage_end
            or len(set(self.release_keys)) != len(self.release_keys)
            or len(set(self.families)) != len(self.families)
        ):
            raise ValueError("来源新鲜度必须声明无歧义的范围和发布身份。")
        return self


class EventTriggerPolicy(CalendarModel):
    policy_id: str = Field(min_length=1)
    known_at: datetime
    lead_hours: int = Field(default=48, ge=24, le=72, strict=True)
    symbols: tuple[EventSymbol, ...] = Field(min_length=1)
    horizons: tuple[Horizon, ...] = Field(min_length=1)
    sources: tuple[SourceFreshnessRule, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_targets(self) -> Self:
        if (
            len(set(self.symbols)) != len(self.symbols)
            or len(set(self.horizons)) != len(self.horizons)
            or len({s.source_id for s in self.sources}) != len(self.sources)
        ):
            raise ValueError("触发政策不能重复同一来源、标的或期限。")
        return self


class EventResearchIntent(CalendarModel):
    schema_version: Literal[1] = 1
    generation: int = Field(ge=1, strict=True)
    event_id: Sha256
    event_revision_hash: Sha256
    event_observation_id: Sha256
    source_id: str
    symbol: EventSymbol
    horizon: Horizon
    policy: EventTriggerPolicy
    target_start: datetime
    target_end: datetime
    due_at: datetime
    planned_at: datetime

    @field_validator("target_start", "target_end", "due_at", "planned_at")
    @classmethod
    def aware(cls, value: datetime) -> datetime:
        return utc(value)

    @model_validator(mode="after")
    def target_clock(self) -> Self:
        if self.target_end != self.target_start + timedelta(
            hours=horizon_hours(self.horizon)
        ) or self.due_at != self.target_start - timedelta(hours=self.policy.lead_hours):
            raise ValueError("事件目标窗口和预案准备时钟不一致。")
        return self

    @property
    def trigger_id(self) -> str:
        return logical_trigger_id(self.event_id, self.symbol, self.horizon, self.policy.policy_id)

    @property
    def request_id(self) -> str:
        return str(uuid5(NAMESPACE_URL, f"decision-hub:event:{self.trigger_id}"))

    @property
    def input_sha256(self) -> str:
        return digest(self.model_dump(mode="json"))


class EventSinkReceipt(CalendarModel):
    request_id: str
    input_sha256: Sha256

    @field_validator("request_id")
    @classmethod
    def canonical_uuid(cls, value: str) -> str:
        if str(UUID(value)) != value:
            raise ValueError("事件请求 ID 必须为规范 UUID。")
        return value


class EventRequestSink(Protocol):
    async def submit(self, intent: EventResearchIntent) -> EventSinkReceipt: ...

    async def lookup(self, request_id: str) -> EventSinkReceipt | None: ...


class EventTriggerState(CalendarModel):
    sequence: int = Field(ge=0, strict=True)
    generation: int = Field(ge=1, strict=True)
    trigger_id: Sha256
    input_sha256: Sha256
    status: TriggerStatus
    recorded_at: datetime
    previous_hash: Sha256
    receipt: EventSinkReceipt | None
    reason: str | None

    @field_validator("recorded_at")
    @classmethod
    def aware(cls, value: datetime) -> datetime:
        return utc(value)

    @property
    def state_hash(self) -> str:
        return digest(self.model_dump(mode="json"))


class EventTriggerRecord(CalendarModel):
    intent: EventResearchIntent
    state: EventTriggerState
