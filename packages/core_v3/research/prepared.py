"""冻结研究时点信息集；保留来源字段和原始十进制字符串。"""

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from packages.core_v3.research.state_machine import JsonValue


def utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("信息集时点必须携带时区。")
    return value.astimezone(UTC)


class PreparedFeature(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)
    feature_type: str
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    known_at: datetime
    data: dict[str, JsonValue]
    source_id: str

    @field_validator("known_at")
    @classmethod
    def normalize_known_at(cls, value: datetime) -> datetime:
        return utc_datetime(value)

    @field_validator("feature_type", "source_id")
    @classmethod
    def nonempty_identifier(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("特征类型和来源 ID 不能为空。")
        return value


class PreparedInformationSet(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)
    schema_version: Literal[1] = 1
    run_id: str
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Literal["4h", "24h", "72h"]
    as_of: datetime
    features: tuple[PreparedFeature, ...]
    missing_feature_types: tuple[str, ...]

    @field_validator("schema_version", mode="before")
    @classmethod
    def exact_schema_version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise ValueError("信息集版本必须是整数 1。")
        return value

    @field_validator("as_of")
    @classmethod
    def normalize_as_of(cls, value: datetime) -> datetime:
        return utc_datetime(value)

    @model_validator(mode="after")
    def valid_boundary(self) -> "PreparedInformationSet":
        if not self.run_id.strip():
            raise ValueError("研究 ID 不能为空。")
        keys = [(item.feature_type, item.source_id, item.known_at) for item in self.features]
        if len(keys) != len(set(keys)):
            raise ValueError("冻结信息集不能重复包含同一特征。")
        if any(item.symbol != self.symbol or item.known_at >= self.as_of for item in self.features):
            raise ValueError("特征必须属于本研究资产且严格早于研究时点。")
        if len(set(self.missing_feature_types)) != len(self.missing_feature_types) or any(
            not kind.strip() for kind in self.missing_feature_types
        ):
            raise ValueError("缺失类型必须是非空且唯一的标识。")
        if set(self.missing_feature_types) & {item.feature_type for item in self.features}:
            raise ValueError("已有特征类型不能同时标为缺失。")
        return self
