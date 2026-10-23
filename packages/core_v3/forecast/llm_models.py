"""模型原答与程序核验后的研究观点分开，元数据不能由模型提供。"""

import math
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from typing import Literal, Self, cast

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from packages.core_v3.forecast.base_rate_models import DECIMAL_CONTEXT, Direction, utc
from packages.core_v3.forecast.probabilities import (
    DIRECTIONS,
    round_probabilities,
    validate_probabilities,
)
from packages.core_v3.horizons import Horizon, horizon_hours


class ForecastResponse(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)
    probabilities: dict[Direction, float]
    adjustment_reason: str
    evidence_source_ids: tuple[str, ...]

    @field_validator("probabilities", mode="before")
    @classmethod
    def valid_distribution(cls, value: object) -> dict[Direction, float]:
        if not isinstance(value, dict):
            raise ValueError("模型概率必须是完整方向对象。")
        return validate_probabilities(cast(dict[str, object], value))

    @field_validator("adjustment_reason")
    @classmethod
    def reason_nonempty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("调整理由不能为空。")
        return value

    @field_validator("evidence_source_ids")
    @classmethod
    def citations_nonempty(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if (
            not value
            or any(not source.strip() for source in value)
            or len(set(value)) != len(value)
        ):
            raise ValueError("至少引用一条真实证据，不能空白或重复计数。")
        return value


class ForecastView(ForecastResponse):
    schema_version: Literal[1] = 1
    run_id: str
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Horizon = "4h"
    as_of: datetime
    target_end: datetime
    view_key: str
    role: str
    base_rate_probabilities: dict[Direction, float]
    base_rate_deltas: dict[Direction, float]
    reference_price: str
    reference_at: datetime
    reference_known_at: datetime
    reference_source_id: str
    session_id: str
    request_id: str
    cassette_id: str
    input_sha256: str
    turn: int
    end_seq: int
    market_anchor: None = None
    calibrator: None = None
    calibrated: Literal[False] = False
    calibration_label: Literal["研究估计，未校准"] = "研究估计，未校准"

    @field_validator("schema_version", "turn", "end_seq", mode="before")
    @classmethod
    def integer_identity(cls, value: object) -> int:
        if type(value) is not int or value < 0:
            raise ValueError("版本与轮次序号必须为非负整数。")
        return value

    @field_validator("calibrated", mode="before")
    @classmethod
    def uncalibrated(cls, value: object) -> bool:
        if type(value) is not bool or value is not False:
            raise ValueError("本研究估计尚未校准。")
        return value

    @field_validator("as_of", "target_end", "reference_at", "reference_known_at")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc(value)

    @field_validator(
        "run_id",
        "view_key",
        "role",
        "reference_source_id",
        "session_id",
        "request_id",
        "cassette_id",
        "input_sha256",
    )
    @classmethod
    def identifier_nonempty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("观点身份与轮次证明不能为空。")
        return value

    @field_validator("base_rate_probabilities", mode="before")
    @classmethod
    def base_distribution(cls, value: object) -> dict[Direction, float]:
        if not isinstance(value, dict):
            raise ValueError("历史基率必须是完整方向对象。")
        return validate_probabilities(cast(dict[str, object], value))

    @model_validator(mode="after")
    def valid_view(self) -> Self:
        if self.target_end != self.as_of + timedelta(hours=horizon_hours(self.horizon)) or not (
            self.reference_at <= self.reference_known_at < self.as_of
        ):
            raise ValueError("研究目标必须匹配期限，参考行情必须严格已知。")
        try:
            price = Decimal(self.reference_price)
        except InvalidOperation as error:
            raise ValueError("参考价格不是有效十进制原文。") from error
        if not price.is_finite() or price <= 0:
            raise ValueError("参考价格必须有限且为正。")
        if self.probabilities != round_probabilities(self.probabilities):
            raise ValueError("研究观点概率须按六位规则保存。")
        if set(self.base_rate_deltas) != set(DIRECTIONS) or any(
            not math.isfinite(value) or not -1 <= value <= 1
            for value in self.base_rate_deltas.values()
        ):
            raise ValueError("基率偏移必须为完整有限方向差值。")
        with localcontext(DECIMAL_CONTEXT):
            for direction in DIRECTIONS:
                expected = Decimal(str(self.probabilities[direction])) - Decimal(
                    str(self.base_rate_probabilities[direction])
                )
                if Decimal(str(self.base_rate_deltas[direction])) != expected:
                    raise ValueError("基率偏移必须由程序计算。")
        return self
