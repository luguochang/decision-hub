"""模型只提供观点与可核对引文；时点和原件身份由本地来源补全。"""

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from packages.core_v3.research.dsh_session import PromptIntent
from packages.core_v3.research.prepared import utc_datetime


class EvidenceProposal(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    role: Literal["key", "counter"]
    claim: str
    quote: str
    source_id: str

    @field_validator("claim", "quote", "source_id")
    @classmethod
    def nonempty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("证据观点、引文与来源不能为空。")
        return value


class EvidenceResponse(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    items: tuple[EvidenceProposal, ...]

    @model_validator(mode="after")
    def enough_evidence(self) -> Self:
        if sum(item.role == "key" for item in self.items) < 3 or not any(
            item.role == "counter" for item in self.items
        ):
            raise ValueError("关键证据至少三条并包含至少一条反证。")
        identities = [(item.role, item.claim, item.quote, item.source_id) for item in self.items]
        if len(set(identities)) != len(identities):
            raise ValueError("同一条证据不能重复计数。")
        return self


class EvidenceItem(EvidenceProposal):
    known_at: datetime
    artifact_observation_id: str

    @field_validator("known_at")
    @classmethod
    def utc_known_at(cls, value: datetime) -> datetime:
        return utc_datetime(value)


class EvidenceBundle(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    schema_version: Literal[1] = 1
    run_id: str
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Literal["4h", "24h", "72h"]
    as_of: datetime
    items: tuple[EvidenceItem, ...]
    session_id: str
    request_id: str
    turn: int
    end_seq: int
    cassette_id: str

    @field_validator("schema_version", mode="before")
    @classmethod
    def exact_version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise ValueError("证据版本必须为整数 1。")
        return value

    @field_validator("as_of")
    @classmethod
    def utc_as_of(cls, value: datetime) -> datetime:
        return utc_datetime(value)

    @model_validator(mode="after")
    def valid_items(self) -> Self:
        EvidenceResponse.model_validate(
            {
                "items": tuple(
                    EvidenceProposal.model_validate(
                        item.model_dump(exclude={"known_at", "artifact_observation_id"})
                    )
                    for item in self.items
                )
            }
        )
        if any(item.known_at >= self.as_of for item in self.items):
            raise ValueError("证据必须严格早于研究时点。")
        return self


class EvidenceExecution(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    run_id: str
    symbol: str
    horizon: str
    as_of: datetime
    prepared_sha256: str
    attempt_id: str
    intent: PromptIntent
    cassette_id: str
    parent_cassette_id: str | None = None
    send: bool
    turn_recorded: bool = False
