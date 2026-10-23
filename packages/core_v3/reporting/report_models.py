"""报告ID绑定稳定业务身份，生成时间和增长的检查点不参与业务指纹。"""

import hashlib
from datetime import datetime, timedelta
from typing import Literal

from pydantic import Field, field_validator, model_validator

from packages.core_v3.forecast.base_rate_models import BaseRateModel, utc
from packages.core_v3.reporting.snapshot_models import canonical_bytes


class PublicationIdentity(BaseRateModel):
    run_id: str = Field(min_length=1)
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Literal["4h", "24h", "72h"]
    as_of: datetime
    target_end: datetime
    review_attempt_id: str = Field(min_length=1)
    review_input_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    plan_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    review_sha256: str = Field(pattern="^[0-9a-f]{64}$")

    @field_validator("as_of", "target_end")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc(value)

    @field_validator("run_id", "review_attempt_id")
    @classmethod
    def nonempty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("发布研究与审核owner不能为空。")
        return value

    @model_validator(mode="after")
    def target_clock(self) -> "PublicationIdentity":
        if self.target_end != self.as_of + timedelta(hours=int(self.horizon[:-1])):
            raise ValueError("发布目标时点须与研究周期一致。")
        return self

    @property
    def business_sha256(self) -> str:
        return hashlib.sha256(canonical_bytes(self.model_dump(mode="json"))).hexdigest()

    @property
    def report_id(self) -> str:
        return "report-" + self.business_sha256


class ReportRecord(BaseRateModel):
    identity: PublicationIdentity
    created_at: datetime
    snapshot_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    file_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    byte_length: int = Field(gt=0)

    @field_validator("created_at")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc(value)

    @property
    def report_id(self) -> str:
        return self.identity.report_id
