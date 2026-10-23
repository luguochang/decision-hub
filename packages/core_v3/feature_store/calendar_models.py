"""官方发布日历、来源政策和物理发布身份；不把指标维度变成独立事件。"""

import calendar
from datetime import date, datetime
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from packages.core_v3.feature_store.consensus_models import EconomicFamily, digest, utc

type Agency = Literal["FED", "BEA", "BLS"]
type Sha256 = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
NEW_YORK_2026_5_SHA256 = "d7f2206b3a45989fc9ad63d558922532fa7352280d5f87176bf1db79cb1d1fa9"


class CalendarModel(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", allow_inf_nan=False)

    @field_validator(
        "schema_version", "year", "month", "row_index", mode="before", check_fields=False
    )
    @classmethod
    def integer(cls, value: object) -> object:
        if value is not None and type(value) is not int:
            raise ValueError("日历版本、年份和序号必须为整数。")
        return value

    @field_validator("known_at", "configured_at", "received_at", "scheduled_at", check_fields=False)
    @classmethod
    def utc_time(cls, value: datetime | None) -> datetime | None:
        return None if value is None else utc(value)


class TimezonePolicy(CalendarModel):
    policy_id: str = Field(min_length=1)
    known_at: datetime
    zone: Literal["America/New_York"] = "America/New_York"
    tzdata_version: Literal["2026.5"]
    tzif_sha256: Sha256
    supporting_observation_ids: tuple[Sha256, ...] = Field(min_length=1)

    @field_validator("tzif_sha256")
    @classmethod
    def pinned_new_york_data(cls, value: str) -> str:
        if value != NEW_YORK_2026_5_SHA256:
            raise ValueError("America/New_York 2026.5 必须绑定已核验的固定 TZif 原件。")
        return value


class EventBinding(CalendarModel):
    release_key: str = Field(min_length=1)
    event_group_key: str = Field(min_length=1)
    family: EconomicFamily
    phase: Literal["release", "decision", "press_conference", "minutes"]
    release_stage: Literal["none", "advance", "second", "final", "updated", "unknown"]
    title: str = Field(min_length=1)
    reference: str
    metric_ids: tuple[str, ...]

    @model_validator(mode="after")
    def semantic_identity(self) -> Self:
        if (self.family == "FOMC") != (self.phase != "release"):
            raise ValueError("FOMC 阶段与普通数据发布不可混用。")
        if len(set(self.metric_ids)) != len(self.metric_ids):
            raise ValueError("同一物理发布的指标绑定不得重复。")
        prefixes = (
            ("us.nfp.", "us.unemployment.", "us.employment.")
            if self.family == "NFP"
            else (f"us.{self.family.lower()}.",)
        )
        if any(not value.startswith(prefixes) for value in self.metric_ids):
            raise ValueError("发布族与指标身份不一致。")
        if self.family != "GDP" and self.release_stage != "none":
            raise ValueError("GDP 估计版次不能借用给其他发布。")
        if (
            self.release_stage not in {"none", "unknown"}
            and self.release_stage not in self.title.lower()
        ):
            raise ValueError("估计版次必须由提供方发布标题支持。")
        return self


class CalendarSourceSpec(CalendarModel):
    source_id: str = Field(min_length=1)
    agency: Agency
    kind: Literal["fed_monthly", "bea_yearly", "bls_yearly", "bls_monthly"]
    source_uri: str
    year: int = Field(ge=1900, le=9998)
    month: int | None = Field(ge=1, le=12)
    coverage_start: date
    coverage_end: date
    configured_at: datetime
    timezone_policy: TimezonePolicy
    bindings: tuple[EventBinding, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def source_scope(self) -> Self:
        hosts = {"FED": "www.federalreserve.gov", "BEA": "www.bea.gov", "BLS": "www.bls.gov"}
        uri = urlsplit(self.source_uri)
        if (
            uri.scheme != "https"
            or uri.netloc != hosts[self.agency]
            or uri.query
            or uri.fragment
            or not uri.path.startswith("/")
        ):
            raise ValueError("日历必须绑定固定官方 HTTPS 来源。")
        if not self.kind.startswith(self.agency.lower()):
            raise ValueError("日历格式与发布机构不一致。")
        if self.month is None:
            start, end = date(self.year, 1, 1), date(self.year, 12, 31)
        else:
            start = date(self.year, self.month, 1)
            end = date(self.year, self.month, calendar.monthrange(self.year, self.month)[1])
        if (self.coverage_start, self.coverage_end) != (start, end):
            raise ValueError("来源覆盖范围必须明确匹配其年度或月份。")
        if self.kind.endswith("monthly") != (self.month is not None):
            raise ValueError("月度与年度日历范围不一致。")
        if len({b.release_key for b in self.bindings}) != len(self.bindings):
            raise ValueError("日历绑定存在重复发布身份。")
        families = {b.family for b in self.bindings}
        allowed = {"FED": {"FOMC"}, "BEA": {"GDP", "PCE"}, "BLS": {"CPI", "NFP"}}
        if not families <= allowed[self.agency]:
            raise ValueError("官方来源与其发布族不一致。")
        return self


class EventSchedule(CalendarModel):
    schema_version: Literal[1] = 1
    source_id: str
    agency: Agency
    binding: EventBinding
    local_date: date
    local_date_text: str
    local_time_text: str
    scheduled_at: datetime | None
    precision: Literal["exact", "unknown"]
    status: Literal["scheduled", "postponed", "cancelled"]
    timezone_policy_sha256: Sha256

    @property
    def event_id(self) -> str:
        return digest({"agency": self.agency, "release_key": self.binding.release_key})

    @property
    def schedule_sha256(self) -> str:
        return digest(self.model_dump(mode="json"))

    @model_validator(mode="after")
    def exact_time(self) -> Self:
        if (self.scheduled_at is not None) != (self.precision == "exact"):
            raise ValueError("发布时间精度与归一化时刻不一致。")
        return self


class ParsedCalendarEvent(CalendarModel):
    schedule: EventSchedule
    row_index: int = Field(ge=0)
    row_sha256: Sha256


class CalendarObservation(CalendarModel):
    source: CalendarSourceSpec
    parsed: ParsedCalendarEvent
    received_at: datetime
    artifact_observation_id: Sha256
    timezone_observation_id: Sha256

    @property
    def known_at(self) -> datetime:
        return max(
            self.received_at, self.source.configured_at, self.source.timezone_policy.known_at
        )

    @property
    def observation_id(self) -> str:
        return digest(self.model_dump(mode="json"))


class CalendarFetch(CalendarModel):
    source: CalendarSourceSpec
    received_at: datetime
    complete: bool
    status: int | None
    reason: str | None
    artifact_observation_id: Sha256 | None
    response_sha256: Sha256 | None

    @property
    def fetch_id(self) -> str:
        return digest(self.model_dump(mode="json"))

    @model_validator(mode="after")
    def result_identity(self) -> Self:
        if self.complete and (
            self.status != 200 or self.reason is not None or self.artifact_observation_id is None
        ):
            raise ValueError("成功日历抓取必须有真实响应原件。")
        if not self.complete and not self.reason:
            raise ValueError("日历不可用必须保留原因。")
        if (self.artifact_observation_id is None) != (self.response_sha256 is None):
            raise ValueError("日历原件引用与内容哈希必须配对。")
        return self
