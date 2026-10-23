"""外部评估事实和动作日志；不计算条件，也不宣称执行或送达。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from packages.core_v3.horizons import Horizon
from packages.core_v3.monitoring.models import (
    Digest,
    MonitorModel,
    NotificationTarget,
    ProfileId,
    Symbol,
    digest,
    uuid_text,
)
from packages.core_v3.research.artifacts import ArtifactObservation

EMPTY_HASH = digest("")


class ObservationReference(MonitorModel):
    observation_id: Digest
    content_sha256: Digest
    source_id: str = Field(min_length=1)
    known_at: datetime
    event_at: datetime

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.event_at > self.known_at:
            raise ValueError("观测事件不能晚于原件接收时刻。")
        return self

    @classmethod
    def from_observation(cls, value: ArtifactObservation, *, event_at: datetime) -> Self:
        return cls(
            observation_id=value.observation_id,
            content_sha256=value.content_sha256,
            source_id=value.source_id,
            known_at=value.known_at,
            event_at=event_at,
        )


class ConditionEvaluation(MonitorModel):
    result: Literal["match", "no_match", "unknown", "expired"]
    checked_at: datetime
    observations: tuple[ObservationReference, ...] = ()
    reason: ProfileId | None = None
    evaluation_version: ProfileId

    @model_validator(mode="after")
    def observations_are_prior(self) -> Self:
        if any(item.known_at >= self.checked_at for item in self.observations):
            raise ValueError("评估只能引用严格早于检查时点的原件。")
        if len({item.observation_id for item in self.observations}) != len(self.observations):
            raise ValueError("评估原件不能重复。")
        if self.result == "unknown" and self.reason is None:
            raise ValueError("未知结果须记录原因，不能冒充条件不成立。")
        return self


class ConditionLog(MonitorModel):
    monitor_id: str
    sequence: int = Field(ge=0)
    revision: int = Field(ge=1)
    tick_at: datetime
    evaluation: ConditionEvaluation
    previous_hash: Digest
    entry_hash: Digest

    @model_validator(mode="after")
    def fingerprint(self) -> Self:
        if self.entry_hash != digest(self.model_dump(mode="json", exclude={"entry_hash"})):
            raise ValueError("条件日志指纹不一致。")
        return self


class MonitorTrigger(MonitorModel):
    trigger_id: str = Field(pattern=r"^trigger-[0-9a-f]{64}$")
    monitor_id: str
    revision: int = Field(ge=1)
    definition_sha256: Digest
    log_sequence: int = Field(ge=0)
    log_entry_hash: Digest
    created_at: datetime
    followup_request_id: str | None

    @field_validator("followup_request_id")
    @classmethod
    def request_id(cls, value: str | None) -> str | None:
        return None if value is None else uuid_text(value)


class MonitorAction(MonitorModel):
    action_id: str = Field(pattern=r"^action-[0-9a-f]{64}$")
    trigger_id: str = Field(pattern=r"^trigger-[0-9a-f]{64}$")
    monitor_id: str
    revision: int = Field(ge=1)
    kind: Literal["notification", "followup"]
    symbol: Symbol
    horizon: Horizon
    request_id: str | None = None
    target: NotificationTarget | None = None
    source_report_id: str | None = Field(default=None, pattern=r"^report-[0-9a-f]{64}$")

    @model_validator(mode="after")
    def branch(self) -> Self:
        if self.kind == "followup":
            if self.request_id is None or self.target is not None:
                raise ValueError("后继动作须保留唯一请求ID。")
            uuid_text(self.request_id)
        elif self.target is None or self.request_id is not None:
            raise ValueError("通知动作只引用配置，不携带凭据或后继请求。")
        expected = digest(self.model_dump(mode="json", exclude={"action_id"}))
        if self.action_id != "action-" + expected:
            raise ValueError("动作ID须绑定不可变意图。")
        return self


type ActionState = Literal[
    "pending", "armed", "acknowledged", "failed", "unknown", "blocked_config"
]


class ActionEvent(MonitorModel):
    action_id: str = Field(pattern=r"^action-[0-9a-f]{64}$")
    sequence: int = Field(ge=0)
    state: ActionState
    owner: str | None
    recorded_at: datetime
    reason: ProfileId | None = None
    receipt_sha256: Digest | None = None
    previous_hash: Digest
    entry_hash: Digest

    @field_validator("owner")
    @classmethod
    def owner_id(cls, value: str | None) -> str | None:
        return None if value is None else uuid_text(value)

    @model_validator(mode="after")
    def fingerprint(self) -> Self:
        if self.entry_hash != digest(self.model_dump(mode="json", exclude={"entry_hash"})):
            raise ValueError("动作日志指纹不一致。")
        return self


@dataclass(frozen=True)
class CheckCommit:
    log: ConditionLog
    trigger: MonitorTrigger | None
