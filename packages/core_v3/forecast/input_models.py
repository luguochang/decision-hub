"""预测业务只接收已核验的冻结输入，不把加载时钟当作市场参考时点。"""

import hashlib
from datetime import UTC, datetime, timedelta
from decimal import Decimal, DecimalException
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate_models import BaseRateResult, canonical_bytes, utc
from packages.core_v3.forecast.long_window_models import validate_long_window_binding
from packages.core_v3.horizons import Horizon, horizon_hours
from packages.core_v3.research.evidence_models import EvidenceBundle
from packages.core_v3.research.prepared import PreparedFeature
from packages.core_v3.research.state_machine import JsonValue


def digest(value: object) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def invalid(reason: str) -> CoreError:
    return CoreError(
        ErrorCode.STAGE_TRANSITION_INVALID, "预测输入未通过冻结原件核验。", reason=reason
    )


class ReferenceInput(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    price: str
    at: datetime
    known_at: datetime
    source_id: str
    artifact_observation_id: str
    feature_sha256: str
    raw_sha256: str


class ForecastInputs(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)
    run_id: str
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Horizon
    as_of: datetime
    target_end: datetime
    base_rate: BaseRateResult
    evidence: EvidenceBundle
    input_manifest: dict[str, JsonValue]
    reference_price: str
    reference_at: datetime
    reference_known_at: datetime
    reference_source_id: str

    @field_validator("as_of", "target_end", "reference_at", "reference_known_at")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc(value)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        expected = self.run_id, self.symbol, self.horizon, self.as_of
        if any(
            (item.run_id, item.symbol, item.horizon, item.as_of) != expected
            for item in (self.base_rate, self.evidence)
        ):
            raise ValueError("上游研究身份或冻结时点不一致。")
        if (
            self.target_end != self.as_of + timedelta(hours=horizon_hours(self.horizon))
            or self.base_rate.target_end != self.target_end
        ):
            raise ValueError("预测目标必须与原研究期限一致。")
        validate_long_window_binding(
            self.input_manifest,
            run_id=self.run_id,
            symbol=self.symbol,
            horizon=self.horizon,
            as_of=self.as_of,
            target_end=self.target_end,
        )
        if (
            not self.reference_source_id.strip()
            or not self.reference_at <= self.reference_known_at < self.as_of
        ):
            raise ValueError("参考行情必须完整、可追溯且严格早于研究时点。")
        try:
            price = Decimal(self.reference_price)
        except DecimalException as error:
            raise ValueError("参考价格必须保留有效十进制原文。") from error
        if not price.is_finite() or price <= 0:
            raise ValueError("参考价格必须是有限正数。")
        return self


def minute_reference(item: PreparedFeature, observation_id: str) -> ReferenceInput:
    data = item.data
    event_time, raw = data.get("event_time"), data.get("raw")
    if not isinstance(event_time, str) or not isinstance(raw, list) or len(raw) != 9:
        raise invalid("reference_original_missing")
    if any(not isinstance(value, str) for value in raw) or raw[8] != "1":
        raise invalid("reference_original_unconfirmed")
    opened = utc(datetime.fromisoformat(event_time))
    if opened.second or opened.microsecond:
        raise invalid("reference_open_not_minute")
    if (
        not isinstance(raw[0], str)
        or not raw[0].isdigit()
        or (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(raw[0])) != opened)
    ):
        raise invalid("reference_original_time_mismatch")
    names = ("open", "high", "low", "close", "volume", "volume_ccy", "volume_quote")
    values = tuple(data.get(name) for name in names)
    if any(not isinstance(value, str) for value in values) or list(values) != raw[1:8]:
        raise invalid("reference_original_price_mismatch")
    numbers = tuple(Decimal(str(value)) for value in values)
    if any(not number.is_finite() or number <= 0 for number in numbers[:4]) or any(
        not number.is_finite() or number < 0 for number in numbers[4:]
    ):
        raise invalid("reference_original_price_invalid")
    opened_price, high, low, closed = numbers[:4]
    if high < max(opened_price, closed) or low > min(opened_price, closed) or high < low:
        raise invalid("reference_original_ohlc_invalid")
    completed = opened + timedelta(minutes=1)
    if completed > item.known_at:
        raise invalid("reference_known_before_close")
    return ReferenceInput(
        price=str(values[3]),
        at=completed,
        known_at=item.known_at,
        source_id=item.source_id,
        artifact_observation_id=observation_id,
        feature_sha256=digest(item.model_dump(mode="json")),
        raw_sha256=digest(raw),
    )
