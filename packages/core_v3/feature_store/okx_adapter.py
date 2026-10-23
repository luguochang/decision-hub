"""保留 OKX 原件，以本地完整响应接收时点冻结市场特征。"""

import argparse
import hashlib
import json
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import cast

import httpx

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.symbols import OKX_INSTRUMENTS, to_okx_inst_id

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
CANDLES = "/api/v5/market/history-candles"
FUNDING = "/api/v5/public/funding-rate-history"
OPEN_INTEREST = "/api/v5/public/open-interest"


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("时间必须携带时区。")
    return value.astimezone(UTC)


def _event_time(value: object) -> datetime:
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError("OKX 事件时间必须是毫秒时间戳字符串。")
    return EPOCH + timedelta(milliseconds=int(value))


def _decimal_text(value: object) -> str:
    if not isinstance(value, str) or not value or not Decimal(value).is_finite():
        raise ValueError("OKX 数值必须是有限十进制字符串。")
    return value


def _record(value: object, inst_id: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("OKX 记录必须是对象。")
    raw = cast(dict[str, object], value)
    if raw.get("instId") != inst_id:
        raise ValueError("OKX 返回了不匹配的合约。")
    return raw


def _optional_decimals(raw: dict[str, object], fields: dict[str, str]) -> dict[str, object]:
    return {
        target: "" if raw[source] == "" else _decimal_text(raw[source])
        for source, target in fields.items()
        if source in raw
    }


def _validate_candle_values(data: dict[str, object]) -> None:
    prices = [Decimal(cast(str, data[name])) for name in ("open", "high", "low", "close")]
    opened, high, low, close = prices
    if min(prices) <= 0 or high < max(opened, close) or low > min(opened, close):
        raise ValueError("已完成 K 线的价格必须为正且符合 OHLC 关系。")
    if any(Decimal(cast(str, data[name])) < 0 for name in ("volume", "volume_ccy", "volume_quote")):
        raise ValueError("已完成 K 线的成交量不得为负。")


def _parse_candle(value: object, _inst_id: str) -> tuple[datetime, dict[str, object] | None]:
    if not isinstance(value, list):
        raise ValueError("OKX K 线必须包含九个字段。")
    raw = cast(list[object], value)
    if len(raw) != 9:
        raise ValueError("OKX K 线必须包含九个字段。")
    event_time = _event_time(raw[0])
    if raw[8] not in ("0", "1"):
        raise ValueError("OKX K 线确认状态无效。")
    if raw[8] == "0":
        return event_time, None
    names = ("open", "high", "low", "close", "volume", "volume_ccy", "volume_quote")
    data: dict[str, object] = {
        name: _decimal_text(item) for name, item in zip(names, raw[1:8], strict=True)
    }
    _validate_candle_values(data)
    data.update(event_time=event_time.isoformat(), raw=raw)
    return event_time, data


def _parse_funding(value: object, inst_id: str) -> tuple[datetime, dict[str, object]]:
    raw = _record(value, inst_id)
    event_time = _event_time(raw["fundingTime"])
    return event_time, {
        "event_time": event_time.isoformat(),
        "funding_rate": _decimal_text(raw["fundingRate"]),
        **_optional_decimals(raw, {"realizedRate": "realized_rate"}),
        "raw": raw,
    }


def _parse_oi(value: object, inst_id: str) -> tuple[datetime, dict[str, object]]:
    raw = _record(value, inst_id)
    if raw.get("instType") != "SWAP":
        raise ValueError("OKX 持仓量不是永续合约。")
    event_time = _event_time(raw["ts"])
    return event_time, {
        "event_time": event_time.isoformat(),
        "oi": _decimal_text(raw["oi"]),
        **_optional_decimals(raw, {"oiCcy": "oi_ccy", "oiUsd": "oi_usd"}),
        "raw": raw,
    }


def _failure(endpoint: str, reason: str, **context: object) -> CoreError:
    return CoreError(
        ErrorCode.FEATURE_NOT_FOUND,
        "OKX 特征采集失败，请检查来源响应。",
        endpoint=endpoint,
        reason=reason,
        **context,
    )


def _feature(
    symbol: str, feature_type: str, endpoint: str, known_at: datetime, data: dict[str, object]
) -> Feature:
    raw_json = json.dumps(data["raw"], sort_keys=True, separators=(",", ":"), allow_nan=False)
    digest = hashlib.sha256(raw_json.encode("utf-8")).hexdigest()
    granularity = ":1H" if feature_type == "kline_1h" else ""
    source_id = f"okx:{endpoint.rsplit('/', 1)[-1]}{granularity}:{to_okx_inst_id(symbol)}:{digest}"
    return Feature(feature_type, symbol, known_at, data, source_id)


def _completed_observation(feature: Feature) -> bool:
    duration = {"kline_1m": timedelta(minutes=1), "kline_1h": timedelta(hours=1)}
    if feature.feature_type not in duration:
        return True
    opened = feature.data.get("event_time")
    if not isinstance(opened, str):
        return False
    try:
        return (
            _utc(datetime.fromisoformat(opened)) + duration[feature.feature_type]
            <= feature.known_at
        )
    except (ValueError, OverflowError):
        return False


class OKXAdapter:
    def __init__(
        self,
        store: FeatureStore,
        client: httpx.Client,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        base_url: str = "https://www.okx.com",
    ) -> None:
        self.store = store
        self.client = client
        self.clock = clock
        self.base_url = base_url.rstrip("/")

    def _request(self, endpoint: str, params: dict[str, str]) -> tuple[list[object], datetime]:
        try:
            response = self.client.get(self.base_url + endpoint, params=params)
            known_at = _utc(self.clock())
            response.raise_for_status()
        except httpx.HTTPError as error:
            context: dict[str, object] = {"exception_type": type(error).__name__}
            if isinstance(error, httpx.HTTPStatusError):
                context["status"] = error.response.status_code
            raise _failure(endpoint, "http_error", detail=str(error), **context) from error
        try:
            payload: object = response.json()
            if not isinstance(payload, dict):
                raise ValueError("OKX 响应必须是对象。")
            envelope = cast(dict[str, object], payload)
            if envelope.get("code") != "0":
                raise _failure(
                    endpoint, "api_error", api_code=envelope.get("code"), msg=envelope.get("msg")
                )
            data = envelope.get("data")
            if not isinstance(data, list):
                raise ValueError("OKX data 必须是数组。")
            return cast(list[object], data), known_at
        except ValueError as error:
            raise _failure(endpoint, "invalid_response", detail=str(error)) from error

    def _write_new(self, symbol: str, feature_type: str, features: list[Feature]) -> int:
        existing = self.store.get_features_as_of(
            symbol, datetime.max.replace(tzinfo=UTC), [feature_type]
        )
        seen = {feature.source_id for feature in existing if _completed_observation(feature)}
        new: list[Feature] = []
        for feature in features:
            if feature.source_id not in seen:
                new.append(feature)
                seen.add(feature.source_id)
        return self.store.write_features(new)

    def _history(
        self,
        symbol: str,
        start: datetime,
        end: datetime,
        endpoint: str,
        feature_type: str,
        *,
        bar: str = "1m",
        limit: str = "100",
    ) -> int:
        start, end = _utc(start), _utc(end)
        if start >= end:
            raise ValueError("开始时间必须早于结束时间。")
        inst_id = to_okx_inst_id(symbol)
        delta = end - EPOCH
        cursor = (delta // timedelta(microseconds=1) + 999) // 1000
        parser = _parse_candle if endpoint == CANDLES else _parse_funding
        total = 0
        while True:
            params = {"instId": inst_id, "after": str(cursor), "limit": limit}
            if endpoint == CANDLES:
                params["bar"] = bar
            raw_items, known_at = self._request(endpoint, params)
            if not raw_items:
                return total
            try:
                items = [parser(raw, inst_id) for raw in raw_items]
            except (ValueError, KeyError, TypeError, OverflowError, InvalidOperation) as error:
                raise _failure(endpoint, "invalid_data", detail=str(error)) from error
            oldest = min(event_time for event_time, _ in items)
            next_cursor = (oldest - EPOCH) // timedelta(milliseconds=1)
            if next_cursor >= cursor:
                raise _failure(endpoint, "pagination_no_progress", cursor=cursor)
            features = [
                _feature(symbol, feature_type, endpoint, known_at, data)
                for event_time, data in items
                if start <= event_time < end and data is not None
            ]
            total += self._write_new(
                symbol,
                feature_type,
                [feature for feature in features if _completed_observation(feature)],
            )
            if oldest <= start:
                return total
            cursor = next_cursor

    def collect_klines(self, symbol: str, start: datetime, end: datetime) -> int:
        return self._history(symbol, start, end, CANDLES, "kline_1m")

    def collect_hourly_klines(self, symbol: str, start: datetime, end: datetime) -> int:
        return self._history(symbol, start, end, CANDLES, "kline_1h", bar="1H", limit="300")

    def collect_funding_rates(self, symbol: str, start: datetime, end: datetime) -> int:
        return self._history(symbol, start, end, FUNDING, "funding_rate")

    def collect_open_interest(self, symbol: str) -> int:
        inst_id = to_okx_inst_id(symbol)
        raw_items, known_at = self._request(OPEN_INTEREST, {"instType": "SWAP", "instId": inst_id})
        if not raw_items:
            raise _failure(OPEN_INTEREST, "empty_response")
        try:
            data = [_parse_oi(raw, inst_id)[1] for raw in raw_items]
        except (ValueError, KeyError, TypeError, OverflowError, InvalidOperation) as error:
            raise _failure(OPEN_INTEREST, "invalid_data", detail=str(error)) from error
        features = [_feature(symbol, "oi", OPEN_INTEREST, known_at, item) for item in data]
        return self._write_new(symbol, "oi", features)


def _utc_argument(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value)
        if result.utcoffset() != timedelta(0):
            raise ValueError("时间必须明确为 UTC。")
        return result.astimezone(UTC)
    except ValueError as error:
        raise argparse.ArgumentTypeError("请输入带 Z 或 +00:00 的 UTC 时间。") from error


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="采集 OKX 特征到独立 v3 特征仓库。")
    parser.add_argument("--symbol", required=True, choices=tuple(OKX_INSTRUMENTS))
    parser.add_argument("--start", required=True, type=_utc_argument)
    parser.add_argument("--end", required=True, type=_utc_argument)
    args = parser.parse_args(argv)
    symbol, start, end = (
        cast(str, args.symbol),
        cast(datetime, args.start),
        cast(datetime, args.end),
    )
    if start >= end:
        parser.error("开始时间必须早于结束时间。")
    try:
        with FeatureStore() as store, httpx.Client(timeout=30, trust_env=True) as client:
            instance = OKXAdapter(store, client)
            counts = {
                "kline_1m": instance.collect_klines(symbol, start, end),
                "funding_rate": instance.collect_funding_rates(symbol, start, end),
                "oi": instance.collect_open_interest(symbol),
            }
            print(json.dumps({"symbol": symbol, "db_path": str(store.db_path), "written": counts}))
    except CoreError as error:
        print(json.dumps(error.as_log_fields(), ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
