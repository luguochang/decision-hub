"""自包含快照的离线契约；逐项重算内容、来源观察和会话链。"""

import base64
import binascii
import hashlib
import json
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from packages.core_v3.errors import ErrorCode
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchState


def canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("快照时点必须携带时区。")
    return value.astimezone(UTC)


class SnapshotModel(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)


class SnapshotRun(SnapshotModel):
    run_id: str = Field(min_length=1)
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Literal["4h", "24h", "72h"]
    as_of: datetime
    state: ResearchState
    stage: ResearchStage | None
    last_active_stage: ResearchStage | None
    checkpoint: dict[str, JsonValue]
    error_code: ErrorCode | None
    created_at: datetime
    updated_at: datetime
    version: int = Field(ge=0)

    @field_validator("as_of", "created_at", "updated_at")
    @classmethod
    def utc_times(cls, value: datetime) -> datetime:
        return _utc(value)


class SnapshotArtifact(SnapshotModel):
    observation_id: str
    content_sha256: str
    source_id: str = Field(min_length=1)
    source_uri: str = Field(min_length=1)
    known_at: datetime
    media_type: str = Field(min_length=1)
    byte_length: int = Field(ge=0)
    content_b64: str

    @field_validator("known_at")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return _utc(value)

    def content_bytes(self) -> bytes:
        try:
            raw = base64.b64decode(self.content_b64, validate=True)
        except (ValueError, binascii.Error):
            raise ValueError("快照原件不是有效 base64。") from None
        if (
            base64.b64encode(raw).decode("ascii") != self.content_b64
            or len(raw) != self.byte_length
            or hashlib.sha256(raw).hexdigest() != self.content_sha256
        ):
            raise ValueError("快照原件长度或内容哈希不一致。")
        return raw

    @model_validator(mode="after")
    def valid_original(self) -> "SnapshotArtifact":
        self.content_bytes()
        metadata = {
            "content_sha256": self.content_sha256,
            "source_id": self.source_id,
            "source_uri": self.source_uri,
            "known_at": self.known_at.isoformat(timespec="microseconds"),
            "media_type": self.media_type,
        }
        if hashlib.sha256(canonical_bytes(metadata)).hexdigest() != self.observation_id:
            raise ValueError("来源观察标识与原件元数据不一致。")
        if any(not value.strip() for value in (self.source_id, self.source_uri, self.media_type)):
            raise ValueError("来源观察元数据不能为空。")
        return self


class SnapshotLogEntry(SnapshotModel):
    session_id: str = Field(min_length=1)
    sequence: int = Field(ge=0)
    event_seq: int = Field(ge=0, le=2**63 - 1)
    event_json: str
    event: dict[str, JsonValue]
    entry_hash: str
    prefix_hash: str
    logged_at: datetime

    @field_validator("logged_at")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return _utc(value)

    @model_validator(mode="after")
    def valid_entry(self) -> "SnapshotLogEntry":
        if (
            canonical_bytes(self.event).decode("utf-8") != self.event_json
            or type(self.event.get("seq")) is not int
            or self.event["seq"] != self.event_seq
            or not isinstance(self.event.get("type"), str)
            or not self.event["type"]
        ):
            raise ValueError("快照日志事件与原始规范 JSON 不一致。")
        metadata = {
            "session_id": self.session_id,
            "sequence": self.sequence,
            "event_seq": self.event_seq,
            "event_json": self.event_json,
            "logged_at": self.logged_at.isoformat(timespec="microseconds"),
        }
        if hashlib.sha256(canonical_bytes(metadata)).hexdigest() != self.entry_hash:
            raise ValueError("快照日志条目哈希不一致。")
        return self


class SnapshotSessionLog(SnapshotModel):
    session_id: str = Field(min_length=1)
    availability: Literal["available", "empty", "not_supplied"]
    entries: tuple[SnapshotLogEntry, ...]

    @model_validator(mode="after")
    def valid_chain(self) -> "SnapshotSessionLog":
        if bool(self.entries) != (self.availability == "available") or not self.session_id.strip():
            raise ValueError("会话日志可用状态与真实条目不一致。")
        previous = hashlib.sha256(b"").hexdigest()
        prior_event_seq = -1
        for index, entry in enumerate(self.entries):
            expected = hashlib.sha256((previous + entry.entry_hash).encode("ascii")).hexdigest()
            if (
                entry.session_id != self.session_id
                or entry.sequence != index
                or entry.event_seq <= prior_event_seq
                or entry.prefix_hash != expected
            ):
                raise ValueError("快照日志前缀链或序号不一致。")
            previous, prior_event_seq = entry.prefix_hash, entry.event_seq
        return self


class SnapshotBody(SnapshotModel):
    capture_kind: Literal["research_snapshot"]
    run: SnapshotRun
    generated_at: datetime
    artifacts: tuple[SnapshotArtifact, ...]
    session_logs: tuple[SnapshotSessionLog, ...]

    @field_validator("generated_at")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return _utc(value)

    @model_validator(mode="after")
    def valid_references(self) -> "SnapshotBody":
        observation_ids = [item.observation_id for item in self.artifacts]
        session_ids = [item.session_id for item in self.session_logs]
        if len(set(observation_ids)) != len(observation_ids) or len(set(session_ids)) != len(
            session_ids
        ):
            raise ValueError("快照不能重复引用同一观察或会话。")
        if any(item.known_at >= self.run.as_of for item in self.artifacts):
            raise ValueError("研究引用原件必须严格早于研究时点。")
        return self


class ResearchSnapshot(SnapshotModel):
    schema_version: Literal[1]
    body: SnapshotBody
    body_sha256: str = Field(min_length=64, max_length=64, pattern="^[0-9a-f]+$")

    @field_validator("schema_version", mode="before")
    @classmethod
    def exact_version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise ValueError("不支持的快照版本。")
        return value

    @model_validator(mode="after")
    def valid_body_hash(self) -> "ResearchSnapshot":
        if (
            hashlib.sha256(canonical_bytes(self.body.model_dump(mode="json"))).hexdigest()
            != self.body_sha256
        ):
            raise ValueError("快照主体哈希不一致。")
        return self
