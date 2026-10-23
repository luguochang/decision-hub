"""基率输入保留真实小时原文，标签规则与十进制上下文显式冻结。"""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Context, Decimal, DecimalException, localcontext
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from ..horizons import Horizon, horizon_hours, parse_horizon

DECIMAL_CONTEXT = Context(prec=50, rounding=ROUND_HALF_EVEN)
type Direction = Literal["up", "down", "neutral"]
type Regime = Literal["low", "medium", "high"]


def canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("训练时点必须携带时区。")
    return value.astimezone(UTC)


def decimal_text(value: Decimal) -> str:
    with localcontext(DECIMAL_CONTEXT):
        return "0" if value == 0 else format(value.normalize(), "f")


class BaseRateModel(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)

    @field_validator(
        "version",
        "schema_version",
        "window_days",
        "warmup_hours",
        "volatility_hours",
        "horizon_hours",
        "minimum_matches",
        "probability_digits",
        "decimal_precision",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def integer_tags(cls, value: object) -> int:
        if type(value) is not int:
            raise ValueError("版本与固定整数配置不能用布尔或浮点数替代。")
        return value


class BaseRateConfig(BaseRateModel):
    version: Literal[1, 2] = 1
    window_days: Literal[365, 730] = 365
    warmup_hours: Literal[25] = 25
    volatility_hours: Literal[24] = 24
    horizon_hours: Literal[4, 24, 72] = 4
    minimum_matches: Literal[60] = 60
    probability_digits: Literal[6] = 6
    decimal_precision: Literal[50] = 50
    neutral_threshold: Decimal = Decimal("0.005")
    regime_quantiles: tuple[Decimal, Decimal] = (Decimal("0.33"), Decimal("0.67"))
    quantile_method: Literal["R7_linear"] = "R7_linear"
    volatility_method: Literal["sqrt_sum_squared_simple_returns"] = (
        "sqrt_sum_squared_simple_returns"
    )

    @model_validator(mode="after")
    def fixed_rules(self) -> Self:
        if (self.version, self.horizon_hours, self.window_days) not in (
            (1, 4, 365),
            (2, 24, 365),
            (2, 72, 730),
        ):
            raise ValueError("基率版本、期限与训练窗口必须使用预声明组合。")
        if self.neutral_threshold != Decimal("0.005") or self.regime_quantiles != (
            Decimal("0.33"),
            Decimal("0.67"),
        ):
            raise ValueError("本配置版本的标签与环境阈值固定，不允许降低门槛。")
        return self

    @property
    def sha256(self) -> str:
        return hashlib.sha256(canonical_bytes(self.model_dump(mode="json"))).hexdigest()


def base_rate_config(horizon: Horizon) -> BaseRateConfig:
    selected = parse_horizon(horizon)
    if selected == "4h":
        return BaseRateConfig()
    return BaseRateConfig(
        version=2,
        horizon_hours=24 if selected == "24h" else 72,
        window_days=365 if selected == "24h" else 730,
    )


def base_rate_target_definition(horizon: Horizon) -> str:
    selected = parse_horizon(horizon)
    hours = horizon_hours(selected)
    anchor = (
        f"UTC每{hours}小时锚"
        if selected == "4h"
        else ("UTC每日锚" if selected == "24h" else "UTC epoch起每72小时非重叠锚")
    )
    return (
        f"历史按{anchor}收盘至{hours}小时后收盘，±0.5%含边界为neutral；当前目标截止as_of+{selected}"
    )


class HourlyCandle(BaseRateModel):
    open_at: datetime
    known_at: datetime
    source_id: str
    open: str
    high: str
    low: str
    close: str
    volume: str
    volume_ccy: str
    volume_quote: str
    raw: tuple[str, ...]

    @field_validator("open_at", "known_at")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc(value)

    @property
    def close_at(self) -> datetime:
        return self.open_at + timedelta(hours=1)

    @model_validator(mode="after")
    def completed_original(self) -> Self:
        if not self.source_id.strip() or any(
            (self.open_at.minute, self.open_at.second, self.open_at.microsecond)
        ):
            raise ValueError("小时原件须有来源且按 UTC 整点开盘。")
        if len(self.raw) != 9 or self.raw[8] != "1" or not self.raw[0].isdigit():
            raise ValueError("仅接受真实九字段且确认完成的小时K线。")
        try:
            original_time = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(
                milliseconds=int(self.raw[0])
            )
        except OverflowError as error:
            raise ValueError("原始小时开盘时间超出范围。") from error
        if original_time != self.open_at:
            raise ValueError("原始开盘时间与小时记录不一致。")
        values = (
            self.open,
            self.high,
            self.low,
            self.close,
            self.volume,
            self.volume_ccy,
            self.volume_quote,
        )
        if tuple(self.raw[1:8]) != values:
            raise ValueError("OHLCV 必须保留原文，不能与原始响应不一致。")
        try:
            numbers = tuple(Decimal(value) for value in values)
        except DecimalException as error:
            raise ValueError("原始 OHLCV 不是有效十进制数字。") from error
        if any(not value.is_finite() or value <= 0 for value in numbers[:4]) or any(
            not value.is_finite() or value < 0 for value in numbers[4:]
        ):
            raise ValueError("价格必须为正，数量不能为负，均须有限。")
        opened, high, low, closed = numbers[:4]
        if high < max(opened, closed) or low > min(opened, closed) or high < low:
            raise ValueError("OHLC 高低价关系不合法。")
        if self.known_at < self.close_at:
            raise ValueError("确认K线不能在其收盘前已被收取。")
        return self


class BaseRateInputs(BaseRateModel):
    schema_version: Literal[1, 2] = 1
    run_id: str
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Horizon
    as_of: datetime
    config: BaseRateConfig
    candles: tuple[HourlyCandle, ...]

    @field_validator("as_of")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc(value)

    @field_validator("candles")
    @classmethod
    def ordered_originals(cls, values: tuple[HourlyCandle, ...]) -> tuple[HourlyCandle, ...]:
        keys = [(item.open_at, item.known_at, item.source_id) for item in values]
        if len(set(keys)) != len(keys):
            raise ValueError("训练清单不能重复同一原始观察。")
        return tuple(sorted(values, key=lambda item: (item.open_at, item.known_at, item.source_id)))

    @model_validator(mode="after")
    def frozen_boundary(self) -> Self:
        if (
            self.config != base_rate_config(self.horizon)
            or self.schema_version != self.config.version
        ):
            raise ValueError("训练清单版本、期限与配置不一致。")
        if not self.run_id.strip():
            raise ValueError("训练清单必须绑定研究。")
        start = self.as_of - timedelta(days=self.config.window_days, hours=self.config.warmup_hours)
        if any(
            item.known_at >= self.as_of or item.close_at > self.as_of or item.open_at < start
            for item in self.candles
        ):
            raise ValueError("训练数据须来自已知且完整的窗口，不允许未来信息。")
        return self

    @property
    def manifest_sha256(self) -> str:
        return hashlib.sha256(canonical_bytes(self.model_dump(mode="json"))).hexdigest()


class BaseRateSample(BaseRateModel):
    anchor: datetime
    end: datetime
    return_rate: str
    volatility: str
    direction: Direction
    regime: Regime
    known_at: datetime
    source_ids: tuple[str, ...]


class BaseRateResult(BaseRateModel):
    schema_version: Literal[1, 2] = 1
    run_id: str
    symbol: str
    horizon: Horizon = "4h"
    as_of: datetime
    target_end: datetime
    window_start: datetime
    observed_start: datetime
    observed_end: datetime
    reference_at: datetime
    reference_close: str
    current_volatility: str
    current_regime: Regime
    environment_thresholds: dict[str, str]
    environment_pool_count: int
    candidate_count: int
    eligible_count: int
    excluded_counts: dict[str, int]
    matched_count: int
    counts: dict[Direction, int]
    probabilities: dict[Direction, float]
    return_abs_quantiles: dict[str, str]
    samples: tuple[BaseRateSample, ...]
    config: BaseRateConfig
    config_sha256: str
    manifest_sha256: str
    latest_known_at: datetime
    calibrated: Literal[False] = False
    historical_point_in_time: Literal[False] = False
    calibration_label: Literal["经验频率，未校准"] = "经验频率，未校准"
    target_definition: str = (
        "历史按UTC每4小时锚收盘至4小时后收盘，±0.5%含边界为neutral；当前目标截止as_of+4h"
    )

    @model_validator(mode="after")
    def horizon_binding(self) -> Self:
        if (
            self.config != base_rate_config(self.horizon)
            or self.schema_version != self.config.version
            or self.target_end != self.as_of + timedelta(hours=horizon_hours(self.horizon))
            or self.target_definition != base_rate_target_definition(self.horizon)
        ):
            raise ValueError("基率结果的版本、期限、配置与目标定义不一致。")
        return self

    @field_validator("calibrated", "historical_point_in_time", mode="before")
    @classmethod
    def boolean_flags(cls, value: object) -> bool:
        if type(value) is not bool:
            raise ValueError("校准与历史时点标记必须是布尔值。")
        return value
