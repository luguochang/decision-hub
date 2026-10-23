"""只解释 TE REST 原字段；经济学家共识、发布值和自有预测始终分离。"""

import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal, cast

from packages.core_v3.feature_store.consensus_models import (
    EconomicConsensusObservation,
    MetricSpec,
    ReportedUnit,
    ReportedValue,
    canonical,
    digest,
    failure,
    utc,
)

_NUMBER = re.compile(r"([+-]?[0-9]+(?:\.[0-9]+)?)(%|K|M|B|bps)?\Z")
_MULTIPLIERS = {"K": "1000", "M": "1000000", "B": "1000000000"}


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("原始 JSON 存在重复键。")
        result[key] = value
    return result


def response_rows(content: bytes) -> list[dict[str, object]]:
    payload: object = json.loads(content, object_pairs_hook=_object)
    canonical(payload)
    if not isinstance(payload, list):
        raise ValueError("经济共识响应必须是行数组。")
    rows: list[dict[str, object]] = []
    for row in cast(list[object], payload):
        if not isinstance(row, dict):
            raise ValueError("经济共识原件的每行必须为对象。")
        rows.append(cast(dict[str, object], row))
    return rows


def provider_date(value: object) -> datetime:
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("TE Date 必须为提供方 ISO 时间。")
    parsed = datetime.fromisoformat(value)
    # TE REST 的 Date 文档明确为 UTC；这个例外不适用于收取时间和 LastUpdate。
    return utc(parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed)


def reported_value(value: object, unit: ReportedUnit) -> ReportedValue | None:
    if value is None or value in ("", "—"):
        return None
    if not isinstance(value, str):
        raise ValueError("共识数值必须来自提供方原始字符串。")
    match = _NUMBER.fullmatch(value)
    if match is None or (match[2] is not None and match[2] != unit):
        raise ValueError("共识数值的格式或单位不明确。")
    number = Decimal(match[1])
    normalized = format(number, "f")
    multiplier = cast(Literal["1", "1000", "1000000", "1000000000"], _MULTIPLIERS.get(unit, "1"))
    return ReportedValue(raw=value, value=normalized, unit=unit, multiplier=multiplier)


def _text(raw: dict[str, object], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError("经济指标身份字段缺失。")
    return value


def _event_id(raw: dict[str, object]) -> str:
    keys = [key for key in ("CalendarId", "CalendarID") if key in raw]
    if not keys or (len(keys) == 2 and raw[keys[0]] != raw[keys[1]]):
        raise ValueError("经济事件的提供方身份冲突。")
    return _text(raw, keys[0])


def _reference_date(value: object) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("经济指标参考期格式无效。")
    datetime.fromisoformat(value)
    return value


def _release_stage(event: str) -> Literal["advance", "preliminary", "second", "final", "unknown"]:
    tokens = set(re.findall(r"[a-z]+", event.lower()))
    stages = [stage for stage in ("advance", "preliminary", "second", "final") if stage in tokens]
    if len(stages) > 1:
        raise ValueError("经济指标估计版次不明确。")
    return cast(
        Literal["advance", "preliminary", "second", "final", "unknown"],
        stages[0] if stages else "unknown",
    )


def parse_consensus_row(
    raw: dict[str, object],
    metric: MetricSpec,
    *,
    known_at: datetime,
    source_uri: str,
    artifact_observation_id: str,
    row_index: int,
) -> EconomicConsensusObservation:
    try:
        checked = MetricSpec.model_validate(metric.model_dump(mode="python", warnings="error"))
        canonical(raw)
        utc(known_at)
        _validate_identity(raw, checked)
        event_id = _event_id(raw)
        return EconomicConsensusObservation(
            event_id=event_id,
            metric=checked,
            reference=_text(raw, "Reference"),
            reference_date=_reference_date(raw.get("ReferenceDate")),
            scheduled_at=provider_date(raw.get("Date")),
            known_at=known_at,
            schedule_precision="exact" if raw["DateSpan"] == "0" else "estimated",
            provider_updated_raw=_optional_text(raw.get("LastUpdate")),
            consensus=reported_value(raw.get("Forecast"), checked.unit),
            actual=reported_value(raw.get("Actual"), checked.unit),
            previous=reported_value(raw.get("Previous"), checked.unit),
            revised=reported_value(raw.get("Revised"), checked.unit),
            te_forecast=reported_value(raw.get("TEForecast"), checked.unit),
            seasonal_adjustment=_seasonality(raw.get("SeasonalAdjustment")),
            release_stage=_release_stage(checked.event),
            release_source=_text(raw, "Source"),
            release_source_url=_text(raw, "SourceURL"),
            source_id=f"te:calendar:{event_id}:{checked.metric_id}",
            source_uri=source_uri,
            artifact_observation_id=artifact_observation_id,
            row_index=row_index,
            row_sha256=digest(raw),
        )
    except (ValueError, TypeError, OverflowError):
        raise failure("invalid_consensus_row") from None


def _validate_identity(raw: dict[str, object], metric: MetricSpec) -> None:
    for key, expected in (
        ("Country", metric.country),
        ("Ticker", metric.ticker),
        ("Category", metric.category),
        ("Event", metric.event),
        ("Unit", metric.unit),
    ):
        if raw.get(key) != expected:
            raise ValueError("共识的指标原文与声明绑定不一致。")
    if raw.get("DateSpan") not in ("0", "1"):
        raise ValueError("提供方没有明确说明发布时间精度。")


def _optional_text(value: object) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("提供方更新时点须保留为原字符串。")
    return value


def _seasonality(value: object) -> Literal["SA", "NSA", "unknown"]:
    if value is None or value == "":
        return "unknown"
    if value not in ("SA", "NSA"):
        raise ValueError("提供方季调标记无法解释。")
    return value
