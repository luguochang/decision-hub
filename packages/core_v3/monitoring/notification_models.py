"""提醒身份与追加事实；渠道接收不等于实际收件人送达。"""

from datetime import datetime
from typing import Literal, Self, cast
from uuid import NAMESPACE_URL, uuid5

from pydantic import Field, field_validator, model_validator

from packages.core_v3.monitoring.models import Digest, MonitorModel, MonitorRevision, digest
from packages.core_v3.monitoring.records import (
    ConditionLog,
    MonitorAction,
    MonitorTrigger,
    ObservationReference,
)
from packages.core_v3.research.state_machine import JsonValue

type Channel = Literal["webhook", "email", "telegram"]
type NotificationState = Literal[
    "prepared",
    "blocked_config",
    "armed",
    "transport_accepted",
    "receiver_confirmed",
    "failed",
    "unknown",
]


class NotificationModel(MonitorModel):
    @field_validator("prepared_at", "observed_at", check_fields=False)
    @classmethod
    def notification_clock(cls, value: datetime) -> datetime:
        return cls.utc_clock(value)


class NotificationIntent(NotificationModel):
    notification_id: str
    prepared_at: datetime
    action: MonitorAction
    revision: MonitorRevision
    log: ConditionLog
    trigger: MonitorTrigger
    title: str
    text: str
    html: str
    markdown: str

    @property
    def payload(self) -> dict[str, JsonValue]:
        return cast(dict[str, JsonValue], self.model_dump(mode="json", exclude={"prepared_at"}))

    @property
    def payload_sha256(self) -> str:
        return digest(self.payload)

    @model_validator(mode="after")
    def linked(self) -> Self:
        action, revision, log, trigger = self.action, self.revision, self.log, self.trigger
        expected = str(uuid5(NAMESPACE_URL, "decision-hub:notification:" + action.action_id))
        if action.kind != "notification" or self.notification_id != expected:
            raise ValueError("提醒身份必须绑定唯一通知动作。")
        if (action.monitor_id, action.revision, action.trigger_id) != (
            revision.monitor_id,
            revision.revision,
            trigger.trigger_id,
        ):
            raise ValueError("提醒动作与监控修订不一致。")
        if (log.monitor_id, log.revision, log.sequence, log.entry_hash) != (
            trigger.monitor_id,
            trigger.revision,
            trigger.log_sequence,
            trigger.log_entry_hash,
        ):
            raise ValueError("提醒必须绑定真实命中日志。")
        if (
            log.evaluation.result != "match"
            or log.evaluation.checked_at != trigger.created_at
            or trigger.definition_sha256 != revision.definition_sha256
            or self.prepared_at < trigger.created_at
            or (action.symbol, action.horizon) != (revision.spec.symbol, revision.spec.horizon)
        ):
            raise ValueError("提醒来源或时钟不一致。")
        source = revision.spec.source_report
        if action.source_report_id != (None if source is None else source.report_id):
            raise ValueError("提醒报告引用不一致。")
        if "\r" in self.title or "\n" in self.title:
            raise ValueError("提醒标题不能注入邮件头。")
        return self


class NotificationFact(NotificationModel):
    notification_id: str
    sequence: int = Field(ge=0, strict=True)
    state: NotificationState
    observed_at: datetime
    profile_sha256: Digest | None
    destination_sha256: Digest | None
    owner: str | None
    reason: str | None = Field(default=None, pattern=r"^[a-z0-9_]{1,80}$")
    receipt: ObservationReference | None = None
    previous_hash: Digest
    entry_hash: Digest

    @model_validator(mode="after")
    def fingerprint(self) -> Self:
        if self.entry_hash != digest(self.model_dump(mode="json", exclude={"entry_hash"})):
            raise ValueError("通知事实指纹不一致。")
        if self.receipt is not None and self.receipt.known_at > self.observed_at:
            raise ValueError("通知事实不能早于原应答收取。")
        return self
