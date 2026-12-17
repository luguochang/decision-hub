"""页面的只读投影，不改变监控、通知或报告的历史 canonical。"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from packages.core_v3.errors import ErrorCode
from packages.core_v3.monitoring.models import (
    Condition,
    Digest,
    MonitorModel,
    MonitorRevision,
    MonitorView,
    NotificationTarget,
    ReportReference,
    uuid_text,
)
from packages.core_v3.monitoring.notification_models import NotificationFact, NotificationState
from packages.core_v3.monitoring.records import (
    ActionEvent,
    ConditionLog,
    MonitorAction,
    MonitorTrigger,
)


class ReadModel(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)

    @field_validator(
        "created_at",
        "observed_at",
        "prepared_at",
        "updated_at",
        "as_of",
        "known_at",
        "event_at",
        "checked_at",
        "tick_at",
        "recorded_at",
        check_fields=False,
    )
    @classmethod
    def read_clock(cls, value: datetime | None) -> datetime | None:
        return None if value is None else MonitorModel.utc_clock(value)

    @field_validator("monitor_id", "request_id", "notification_id", check_fields=False)
    @classmethod
    def identity(cls, value: str | None) -> str | None:
        return None if value is None else uuid_text(value)


class PublicProfileSummary(NotificationTarget):
    pass


class MonitorSummary(ReadModel):
    view: MonitorView
    latest_check: ConditionLog | None
    verification_scope: Literal["stored_headers"] = "stored_headers"


class MonitorPage(ReadModel):
    items: tuple[MonitorSummary, ...]
    next_cursor: str | None
    observed_at: datetime


class FollowupSummary(ReadModel):
    request_id: str
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Literal["4h", "24h", "72h"]
    status: Literal["not_enqueued", "queued", "active", "waiting", "settled"]
    created_at: datetime | None = None
    updated_at: datetime | None = None
    error_code: ErrorCode | None = None
    error_reason: str | None = Field(default=None, pattern=r"^[a-z0-9_]{1,80}$")
    run_id: str | None = None
    state: Literal["idle", "running", "published", "failed", "cancelled"] | None = None
    stage: (
        Literal["prepare", "evidence", "forecast", "plan", "review", "publish", "done", "failed"]
        | None
    ) = None
    as_of: datetime | None = None
    report_id: str | None = Field(default=None, pattern=r"^report-[0-9a-f]{64}$")


class NotificationSummary(ReadModel):
    state: NotificationState | Literal["not_prepared", "not_enabled"]
    notification_id: str | None = None
    prepared_at: datetime | None = None
    payload_sha256: Digest | None = None
    facts: tuple[NotificationFact, ...] = ()
    full_original_retained: bool | None = None


class ActionDetail(ReadModel):
    action: MonitorAction
    events: tuple[ActionEvent, ...]
    notification: NotificationSummary | None
    followup: FollowupSummary | None


class MonitorDetail(ReadModel):
    view: MonitorView
    latest_check: ConditionLog | None
    trigger: MonitorTrigger | None
    source_state: Literal["none", "verified", "unavailable"]
    source_reason: Literal["source_report_unavailable"] | None
    actions: tuple[ActionDetail, ...]
    actions_truncated: bool
    observed_at: datetime


class MonitorHistory(ReadModel):
    monitor_id: str
    logs: tuple[ConditionLog, ...]
    revisions: tuple[MonitorRevision, ...]
    next_before_sequence: int | None
    observed_at: datetime


class MonitorTemplate(ReadModel):
    source_report: ReportReference
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Literal["4h", "24h", "72h"]
    condition: Condition


class MonitorCommandResult(ReadModel):
    committed: MonitorRevision
    current: MonitorView
