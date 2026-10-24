"""事前冻结的回放输入与结果；来源资格来自单独固定的审计目录。"""

from datetime import datetime
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from packages.core_v3.research.cassette_storage import RequestData

type Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
type Adapter = Literal["http", "native", "legacy_correlated"]
type Status = Literal["matched", "mismatched", "unavailable", "corrupt"]


class Record(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", allow_inf_nan=False)


def relative_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not value
        or path.is_absolute()
        or "\\" in value
        or ":" in value
        or "\x00" in value
        or any(part in {".", "..", ""} for part in value.split("/"))
    ):
        raise ValueError("原件路径必须是证据根目录内的规范相对路径。")
    return value


class OriginalRef(Record):
    path: str
    sha256: Digest
    byte_length: int = Field(ge=0)
    _path = field_validator("path")(relative_path)


class ExchangePin(Record):
    sequence: int = Field(ge=0)
    original: OriginalRef
    request: RequestData


class HttpRecording(Record):
    adapter: Literal["http"]
    version: Literal[1] = 1
    database: OriginalRef
    directory: str
    cassette_id: str = Field(min_length=1)
    exchanges: tuple[ExchangePin, ...] = Field(min_length=1)
    _directory = field_validator("directory")(relative_path)


class NativePrompt(Record):
    session_id: str
    request_id: str
    text: str
    stream_id: str
    baseline: int = -1
    send: bool


class NativeRecording(Record):
    adapter: Literal["native"]
    version: Literal[1] = 1
    database: OriginalRef
    directory: str
    cassette_id: str = Field(min_length=1)
    exchanges: tuple[ExchangePin, ...] = Field(min_length=1)
    prompts: tuple[NativePrompt, ...] = Field(min_length=1)
    _directory = field_validator("directory")(relative_path)


class BindingOriginal(Record):
    role: str
    output_id: str
    schema_version: str
    original: OriginalRef


class LegacyErrorStep(Record):
    sequence: int = Field(ge=0)
    transport_code: str = Field(min_length=1)
    business_error: str = Field(min_length=1)


class LegacyRecording(Record):
    adapter: Literal["legacy_correlated"]
    version: Literal[1] = 1
    run: OriginalRef
    link: OriginalRef
    request: OriginalRef
    observations: tuple[OriginalRef, ...] = Field(min_length=2)
    bindings: tuple[BindingOriginal, ...] = Field(min_length=6)
    prompts: OriginalRef
    expected_errors: tuple[LegacyErrorStep, ...] = Field(min_length=1)
    trust_level: Literal["request_correlated_unverified"] = "request_correlated_unverified"


class Outcome(Record):
    kind: Literal["success", "error", "cancelled"]
    namespace: Literal[
        "http_transport", "http_status", "core", "native_cancel", "legacy_transport", "none"
    ]
    code: str
    business_error: str | None = None
    consumed: int = Field(ge=1)


class ReplayCase(Record):
    schema_version: Literal[1] = 1
    case_id: str = Field(min_length=1)
    operation_id: str = Field(min_length=1)
    recording: Annotated[
        HttpRecording | NativeRecording | LegacyRecording, Field(discriminator="adapter")
    ]
    expected: Outcome


class Origin(Record):
    operation_id: str
    case_sha256: Digest
    stratum: str = Field(min_length=1)
    recorded_failure: Literal[True]
    provenance: Literal["native_recording", "http_recording", "request_correlated_unverified"]
    recording_originals: tuple[OriginalRef, ...] = Field(min_length=1)


class OriginCatalog(Record):
    schema_version: Literal[1] = 1
    auditor: Literal["root_readonly_capture"] = "root_readonly_capture"
    source_capture: OriginalRef
    origins: tuple[Origin, ...]

    @model_validator(mode="after")
    def unique(self) -> "OriginCatalog":
        if len({item.operation_id for item in self.origins}) != len(self.origins):
            raise ValueError("来源目录不能重复计算同一次失败运行。")
        return self


class SuiteRegistration(Record):
    schema_version: Literal[1] = 1
    suite_id: str = Field(min_length=1)
    cases: tuple[OriginalRef, ...] = Field(min_length=1)
    origin_catalog: OriginalRef
    implementation_sha256: Digest
    required_actual_failures: Literal[30] = 30


class CaseResult(Record):
    case_id: str
    operation_id: str | None
    adapter: Adapter | None
    status: Status
    reason: str
    expected: Outcome | None
    observed: Outcome | None
    audited_actual_failure: bool
    source_stratum: str | None
    source_provenance: str | None
    elapsed_seconds: float = Field(ge=0)


class SuiteResult(Record):
    schema_version: Literal[1] = 1
    suite_id: str
    registration_sha256: Digest
    origin_catalog_sha256: Digest
    started_at: datetime
    finished_at: datetime
    clock_basis: Literal["local_system_utc_unverified"] = "local_system_utc_unverified"
    elapsed_seconds: float = Field(ge=0)
    cases: tuple[CaseResult, ...]
    registered: int
    matched: int
    mismatched: int
    unavailable: int
    corrupt: int
    audited_actual_unique_failures: int
    source_strata: dict[str, int]
    qualified_thirty_failures: bool
    scope: Literal["recorded_outcomes_only_not_legacy_internal_execution"] = (
        "recorded_outcomes_only_not_legacy_internal_execution"
    )

    @field_validator("started_at", "finished_at")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        offset = value.utcoffset()
        if offset is None or offset.total_seconds() != 0:
            raise ValueError("回放执行记录必须使用带时区的UTC。")
        return value
