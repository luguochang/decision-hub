"""完整分钟原件的严格传递模型；不将行情条件当作交易许可。"""

from datetime import UTC, datetime, timedelta
from typing import Literal, Self
from urllib.parse import urlencode

from pydantic import Field, field_validator, model_validator

from packages.core_v3.forecast.input_models import minute_reference
from packages.core_v3.monitoring.models import MonitorModel, Symbol, digest
from packages.core_v3.monitoring.records import ObservationReference
from packages.core_v3.research.prepared import PreparedFeature
from packages.core_v3.symbols import to_okx_inst_id

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
ENDPOINT = "https://www.okx.com/api/v5/market/history-candles"


def minute_url(symbol: Symbol, tick_at: datetime) -> str:
    tick = MonitorModel.utc_clock(tick_at)
    if tick.second or tick.microsecond:
        raise ValueError("监控tick必须对齐UTC分钟。")
    params = {
        "instId": to_okx_inst_id(symbol),
        "bar": "1m",
        "limit": "5",
        "after": str((tick - EPOCH) // timedelta(milliseconds=1)),
    }
    return ENDPOINT + "?" + urlencode(params)


class MonitorPolicy(MonitorModel):
    schema_version: Literal[1] = 1
    interval_seconds: Literal[60] = 60
    grace_seconds: Literal[5] = 5
    request_timeout_seconds: Literal[5] = 5
    collection_budget_seconds: Literal[20] = 20

    @field_validator(
        "grace_seconds", "request_timeout_seconds", "collection_budget_seconds", mode="before"
    )
    @classmethod
    def fixed_integers(cls, value: object) -> int:
        return cls.exact_integer(value)


class MinuteObservation(MonitorModel):
    symbol: Symbol
    feature_type: Literal["kline_1m"] = "kline_1m"
    basis: Literal["completed_1m_close"] = "completed_1m_close"
    raw: tuple[str, ...] = Field(min_length=9, max_length=9)
    reference: ObservationReference
    source_uri: str

    @property
    def price(self) -> str:
        return self.raw[4]

    @model_validator(mode="after")
    def original(self) -> Self:
        if not self.raw[0].isascii() or not self.raw[0].isdecimal():
            raise ValueError("分钟原件时间戳须为ASCII毫秒原文。")
        opened = EPOCH + timedelta(milliseconds=int(self.raw[0]))
        names = ("open", "high", "low", "close", "volume", "volume_ccy", "volume_quote")
        data = dict(zip(names, self.raw[1:8], strict=True))
        feature = PreparedFeature.model_validate(
            {
                "feature_type": self.feature_type,
                "symbol": self.symbol,
                "known_at": self.reference.known_at,
                "source_id": self.reference.source_id,
                "data": {**data, "raw": list(self.raw), "event_time": opened.isoformat()},
            }
        )
        checked = minute_reference(feature, self.reference.observation_id)
        if self.reference.event_at != checked.at or self.source_uri != minute_url(
            self.symbol, checked.at
        ):
            raise ValueError("分钟身份、时钟或实际请求URI不一致。")
        expected = f"okx:history-candles:{to_okx_inst_id(self.symbol)}:{digest(list(self.raw))}"
        if self.reference.source_id != expected or self.reference.content_sha256 != digest(
            list(self.raw)
        ):
            raise ValueError("分钟原件哈希与合约来源不一致。")
        return self
