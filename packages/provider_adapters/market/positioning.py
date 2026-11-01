"""Keyless public observations, with independent per-metric failure results."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast
from urllib.parse import urlencode

import httpx

from packages.kernel.decision_hub_kernel.application.research_evidence import (
    ResearchCapabilityError,
)
from packages.kernel.decision_hub_kernel.ports.positioning import (
    SOURCE_TIME_LEAD_TOLERANCE_SECONDS,
    PositioningError,
    PositioningMetric,
    PositioningSnapshotV1,
    PositioningUnit,
    PositioningVenue,
)
from packages.provider_adapters.research.raw_capture import CapturingAsyncClient


@dataclass(frozen=True)
class _Request:
    venue: PositioningVenue
    kind: str
    url: str
    metrics: tuple[PositioningMetric, ...]


def _requests(symbol: str, now: datetime) -> tuple[_Request, ...]:
    base = symbol.removesuffix("USDT")
    requests: list[_Request] = []
    for kind, path, metric in (
        ("oi", "openInterestHist", "oi_value"),
        ("global", "globalLongShortAccountRatio", "global_ls_ratio"),
        ("top", "topLongShortPositionRatio", "top_ls_ratio"),
        ("taker", "takerlongshortRatio", "taker_ratio"),
    ):
        url = f"https://fapi.binance.com/futures/data/{path}?symbol={symbol}&period=5m&limit=2"
        requests.append(_Request("binance", kind, url, (cast(PositioningMetric, metric),)))
    requests.append(_Request("binance", "premium",
        f"https://fapi.binance.com/fapi/v1/premiumIndex?symbol={symbol}",
        ("funding_rate", "basis")))
    inst = f"{base}-USDT-SWAP"
    for kind, path, params, metrics in (
        ("oi", "public/open-interest", {"instType": "SWAP", "instId": inst}, ("oi_value",)),
        ("global", "rubik/stat/contracts/long-short-account-ratio",
         {"ccy": base, "period": "5m"}, ("global_ls_ratio",)),
        ("taker", "rubik/stat/taker-volume", {"ccy": base, "instType": "CONTRACTS",
                                            "period": "5m"}, ("taker_ratio",)),
        ("funding", "public/funding-rate", {"instId": inst}, ("funding_rate",)),
        ("liquidation", "public/liquidation-orders", {"instType": "SWAP", "mgnMode": "cross",
         "ctType": "linear", "uly": f"{base}-USDT", "state": "filled", "limit": "100"},
         ("liq_long_1h", "liq_short_1h")),
    ):
        requests.append(_Request("okx", kind, f"https://www.okx.com/api/v5/{path}?"
                                 + urlencode(params), cast(tuple[PositioningMetric, ...], metrics)))
    requests.append(_Request("bybit", "global", "https://api.bybit.com/v5/market/account-ratio?"
        + urlencode({"category": "linear", "symbol": symbol, "period": "5min", "limit": 2}),
        ("global_ls_ratio",)))
    requests.append(_Request("deribit", "dvol",
        "https://www.deribit.com/api/v2/public/get_volatility_index_data?"
        + urlencode({"currency": base,
                     "start_timestamp": int((now-timedelta(hours=3)).timestamp()*1000),
                     "end_timestamp": int(now.timestamp()*1000), "resolution": "3600"}), ("dvol",)))
    return tuple(requests)


def _unit(venue: PositioningVenue, metric: PositioningMetric) -> PositioningUnit:
    if metric == "oi_value":
        return "USDT" if venue == "binance" else "USD"
    if metric.startswith("liq_"):
        return "USDT"
    return "index_points" if metric == "dvol" else "rate" if metric == "funding_rate" else "ratio"


def _provider_error(code: PositioningError, message: str) -> ResearchCapabilityError:
    return ResearchCapabilityError(code, message, retryable=code in {
        "provider_timeout", "provider_rate_limited", "provider_upstream_unavailable",
        "provider_transport_unavailable"}, origin="provider")


def _checked_payload(venue: PositioningVenue, payload: Any) -> Any:
    code: object = None
    if venue == "okx":
        code = payload["code"]
        if code == "0":
            return payload["data"]
    elif venue == "bybit":
        code = payload["retCode"]
        if code == 0:
            return payload["result"]["list"]
    elif venue == "deribit":
        if "error" not in payload:
            return payload["result"]["data"]
        code = payload["error"]["code"]
    else:
        if not isinstance(payload, dict) or "code" not in payload:
            return payload
        code = payload["code"]
    raise _provider_error("provider_rate_limited" if str(code) in {
        "50011", "50040", "10006", "10028", "-1003"} else "provider_request_rejected",
        f"交易所返回错误代码 {code}")


def _decimal(value: object) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValueError("非数值字段")
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("数值必须有限")
    return result


def _time(value: object) -> datetime:
    milliseconds = _decimal(value)
    if milliseconds != milliseconds.to_integral_value() or milliseconds < 0:
        raise ValueError("毫秒时间戳无效")
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(milliseconds))


def _latest(rows: Any, *, key: str | int, now: datetime, seconds: int = 0) -> Any:
    if not isinstance(rows, list) or not rows:
        raise ValueError("缺少数据行")
    timed: list[tuple[datetime, Any]] = [
        (_time(row[key]) + timedelta(seconds=seconds), row) for row in rows]
    # OHLC closes and taker totals are usable only after their bucket ends.
    eligible = [(end, row) for end, row in timed if not seconds or end <= now]
    if not eligible:
        raise ValueError("没有已结束的统计时段")
    end, row = max(eligible, key=lambda pair: pair[0])
    if end > now + timedelta(seconds=SOURCE_TIME_LEAD_TOLERANCE_SECONDS):
        raise ValueError("数据时间晚于接收时刻")
    return row


def _parse(request: _Request, metric: PositioningMetric, payload: Any, symbol: str,
           now: datetime) -> tuple[Decimal, datetime, tuple[tuple[str, Decimal], ...]]:
    data = _checked_payload(request.venue, payload)
    kind = request.kind
    if request.venue == "binance":
        row = data if kind == "premium" else _latest(data, key="timestamp", now=now,
                                                     seconds=300 if kind == "taker" else 0)
        if kind != "taker" and row["symbol"] != symbol:
            raise ValueError("交易所标的不匹配")
        end = _time(row["time"] if kind == "premium" else row["timestamp"])
        if kind == "taker":
            end += timedelta(minutes=5)
        if metric == "basis":
            mark, index = _decimal(row["markPrice"]), _decimal(row["indexPrice"])
            if min(mark, index) <= 0:
                raise ValueError("标记价和指数价必须为正")
            return (mark-index)/index, end, (("markPrice", mark), ("indexPrice", index))
        field = {"oi": "sumOpenInterestValue", "global": "longShortRatio",
                 "top": "longShortRatio", "taker": "buySellRatio",
                 "premium": "lastFundingRate"}[kind]
        value = _decimal(row[field])
        return value, end, ((field, value),)
    if request.venue == "okx":
        return _parse_okx(request, data, symbol, now)
    if request.venue == "bybit":
        row = _latest(data, key="timestamp", now=now)
        if row["symbol"] != symbol:
            raise ValueError("交易所标的不匹配")
        buy, sell = _decimal(row["buyRatio"]), _decimal(row["sellRatio"])
        if not 0 <= buy <= 1 or not 0 < sell <= 1 or abs(buy+sell-1) > Decimal("0.0001"):
            raise ValueError("账户多空占比无效")
        return buy/sell, _time(row["timestamp"]), (("buyRatio", buy), ("sellRatio", sell))
    row = _latest(data, key=0, now=now, seconds=3600)
    return _decimal(row[4]), _time(row[0])+timedelta(hours=1), (("close", _decimal(row[4])),)


def _parse_okx(request: _Request, data: Any, symbol: str,
               now: datetime) -> tuple[Decimal, datetime, tuple[tuple[str, Decimal], ...]]:
    if request.kind in {"global", "taker"}:
        row = _latest(data, key=0, now=now)
        if request.kind == "global":
            value = _decimal(row[1])
            return value, _time(row[0]), (("longShortRatio", value),)
        sell, buy = _decimal(row[1]), _decimal(row[2])
        if sell <= 0 or buy < 0:
            raise ValueError("主动买卖量无效")
        return buy/sell, _time(row[0]), (("buyVol", buy), ("sellVol", sell))
    row = _latest(data, key="ts", now=now)
    if row["instId"] != symbol.removesuffix("USDT") + "-USDT-SWAP":
        raise ValueError("交易所标的不匹配")
    field = "oiUsd" if request.kind == "oi" else "fundingRate"
    value = _decimal(row[field])
    return value, _time(row["ts"]), ((field, value),)


def _liquidations(data: Any, instrument: Any, symbol: str, metric: PositioningMetric,
                  now: datetime) -> dict[str, Any]:
    inst_id = symbol.removesuffix("USDT") + "-USDT-SWAP"
    if not isinstance(data, list):
        raise ValueError("爆仓数据必须为列表")
    details = []
    for row in data:
        if row["instId"] != inst_id:
            raise ValueError("爆仓合约不匹配")
        details.extend(row["details"])
    times = [_time(row["ts"]) for row in details]
    start, end = (min(times), max(times)) if times else (None, None)
    window_start = now - timedelta(hours=1)
    status = "ok" if (start is not None and end is not None
                      and start <= window_start and end >= now) else "partial"
    total, originals = Decimal(0), ()
    if details:
        specs = _checked_payload("okx", instrument)
        if len(specs) != 1:
            raise ValueError("爆仓合约规格必须唯一")
        spec = specs[0]
        if (spec["instId"] != inst_id or spec["instType"] != "SWAP" or spec["ctType"] != "linear"
                or spec["settleCcy"] != "USDT" or spec["ctValCcy"] != symbol.removesuffix("USDT")):
            raise ValueError("爆仓合约规格不匹配")
        face, mult = _decimal(spec["ctVal"]), _decimal(spec["ctMult"])
        if min(face, mult) <= 0:
            raise ValueError("合约面值及乘数必须为正")
        count = 0
        for row, timestamp in zip(details, times, strict=True):
            side = row["posSide"]
            if side == "net":
                side = {"sell": "long", "buy": "short"}[row["side"]]
            if side not in {"long", "short"} or row["side"] != (
                    "sell" if side == "long" else "buy"):
                raise ValueError("爆仓方向无效")
            quantity, price = _decimal(row["sz"]), _decimal(row["bkPx"])
            if quantity <= 0 or price <= 0:
                raise ValueError("爆仓数量或价格无效")
            if (window_start <= timestamp <= now
                    and side == ("long" if metric == "liq_long_1h" else "short")):
                total += quantity * face * mult * price
                count += 1
        originals = (("ctVal", face), ("ctMult", mult), ("window_sample_count", Decimal(count)))
    return {"value": total, "period_end": end or now, "raw_values": originals, "status": status,
            "coverage_start": start, "coverage_end": end}


class PositioningAdapter:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None,
                 proxy: str | None = None, clock: Callable[[], datetime] | None = None) -> None:
        self.transport = transport
        self.proxy = proxy
        self.clock = clock or (lambda: datetime.now(UTC))

    async def fetch(self, symbol: str) -> tuple[PositioningSnapshotV1, ...]:
        normalized = symbol.upper().replace("-USDT-SWAP", "USDT").replace("-", "")
        normalized = normalized + "USDT" if normalized in {"BTC", "ETH"} else normalized
        if normalized not in {"BTCUSDT", "ETHUSDT"}:
            raise ValueError("positioning_symbol_unsupported")
        async with CapturingAsyncClient(timeout=10, trust_env=False, proxy=self.proxy,
                                        transport=self.transport) as client:
            skew = await self._clock_skew(client)
            groups = await asyncio.gather(*(self._fetch(client, request, normalized)
                for request in _requests(normalized, self.clock())))
        return tuple(row.model_copy(update={"clock_skew_seconds": skew})
                     for group in groups for row in group)

    async def _clock_skew(self, client: CapturingAsyncClient) -> float | None:
        try:
            response = await client.get("https://api.binance.com/api/v3/time")
            received = self.clock()
            response.raise_for_status()
            return (_time(response.json()["serverTime"]) - received).total_seconds()
        except (httpx.HTTPError, ValueError, ArithmeticError, TypeError, KeyError, OverflowError):
            return None

    async def _fetch(self, client: CapturingAsyncClient, request: _Request,
                     symbol: str) -> tuple[PositioningSnapshotV1, ...]:
        raw_hash: str | None = None
        instrument: Any = None
        fetched = self.clock()
        try:
            response = await client.get(request.url)
            fetched = self.clock()
            raw_hash = hashlib.sha256(response.content).hexdigest()
            response.raise_for_status()
            payload = response.json(parse_float=Decimal)
            if request.kind == "liquidation" and any(
                    row["details"] for row in _checked_payload("okx", payload)):
                url = "https://www.okx.com/api/v5/public/instruments?" + urlencode({
                    "instType": "SWAP", "instId": symbol.removesuffix("USDT") + "-USDT-SWAP"})
                metadata = await client.get(url)
                metadata.raise_for_status()
                instrument = metadata.json(parse_float=Decimal)
        except ResearchCapabilityError as error:
            return tuple(self._failure(request, metric, symbol, fetched, raw_hash, error)
                         for metric in request.metrics)
        except httpx.TimeoutException:
            error = _provider_error("provider_timeout", "公开持仓请求超时")
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            error = _provider_error("provider_rate_limited" if status == 429 else
                "provider_upstream_unavailable" if status >= 500 else "provider_request_rejected",
                f"公开持仓接口返回HTTP {status}")
        except httpx.DecodingError:
            error = _provider_error("provider_output_invalid", "公开持仓响应编码无效")
        except httpx.RequestError:
            error = _provider_error("provider_transport_unavailable", "公开持仓传输失败")
        except (ValueError, ArithmeticError, TypeError, KeyError, IndexError, OverflowError):
            error = _provider_error("provider_output_invalid", "公开持仓响应结构或数值无效")
        else:
            return tuple(self._result(request, metric, symbol, fetched, raw_hash,
                                      payload, instrument)
                         for metric in request.metrics)
        fetched = self.clock()
        return tuple(self._failure(request, metric, symbol, fetched, raw_hash, error)
                     for metric in request.metrics)

    def _result(self, request: _Request, metric: PositioningMetric, symbol: str,
                fetched: datetime, raw_hash: str, payload: Any,
                instrument: Any) -> PositioningSnapshotV1:
        try:
            if request.kind == "liquidation":
                return PositioningSnapshotV1(symbol=cast(Any, symbol), venue=request.venue,
                    metric=metric, unit=_unit(request.venue, metric), fetched_at=fetched,
                    source_url=request.url, raw_sha256=raw_hash,
                    **_liquidations(_checked_payload("okx", payload), instrument,
                                    symbol, metric, fetched))
            value, end, originals = _parse(request, metric, payload, symbol, fetched)
            return PositioningSnapshotV1(symbol=cast(Any, symbol), venue=request.venue,
                metric=metric, status="ok", value=value, unit=_unit(request.venue, metric),
                period_end=end, fetched_at=fetched, source_url=request.url, raw_sha256=raw_hash,
                raw_values=originals)
        except ResearchCapabilityError as error:
            return self._failure(request, metric, symbol, fetched, raw_hash, error)
        except (ValueError, ArithmeticError, TypeError, KeyError, IndexError, OverflowError) as exc:
            return self._failure(request, metric, symbol, fetched, raw_hash,
                _provider_error("provider_output_invalid", f"持仓数据无效：{exc}"))

    @staticmethod
    def _failure(request: _Request, metric: PositioningMetric, symbol: str, fetched: datetime,
                 raw_hash: str | None, error: ResearchCapabilityError) -> PositioningSnapshotV1:
        return PositioningSnapshotV1(symbol=cast(Any, symbol), venue=request.venue, metric=metric,
            status="error", unit=_unit(request.venue, metric), fetched_at=fetched,
            source_url=request.url, raw_sha256=raw_hash,
            error_code=cast(PositioningError, error.error_code), error_message=str(error))
