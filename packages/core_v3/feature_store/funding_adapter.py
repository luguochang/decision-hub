"""独立保存公开预估资金费报价；结算时钟不等同于收取时点。"""

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal, DecimalException
from typing import cast

import httpx

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.research.state_machine import JsonValue
from packages.core_v3.symbols import to_okx_inst_id

FUNDING_QUOTE_PATH = "/api/v5/public/funding-rate"
FUNDING_QUOTE_URL = "https://www.okx.com" + FUNDING_QUOTE_PATH


def canonical_raw(raw: object) -> bytes:
    return json.dumps(
        raw, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _time(value: object) -> datetime:
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError("资金费时钟须为毫秒时间戳字符串。")
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(value))


def funding_data(symbol: str, raw: dict[str, JsonValue]) -> dict[str, JsonValue]:
    if raw.get("instType") != "SWAP" or raw.get("instId") != to_okx_inst_id(symbol):
        raise ValueError("资金费报价合约不一致。")
    rate = raw.get("fundingRate")
    if not isinstance(rate, str) or not rate or not Decimal(rate).is_finite():
        raise ValueError("资金费报价须为有限十进制字符串。")
    funding, following, stamped = (
        _time(raw[key]) for key in ("fundingTime", "nextFundingTime", "ts")
    )
    if following <= funding:
        raise ValueError("资金费周期须由递增的真实结算时钟确定。")
    original = cast(dict[str, JsonValue], json.loads(canonical_raw(raw)))
    return {
        "funding_rate": rate,
        "funding_time": funding.isoformat(),
        "next_funding_time": following.isoformat(),
        "event_time": stamped.isoformat(),
        "raw": original,
    }


def funding_source_id(symbol: str, raw: dict[str, JsonValue]) -> str:
    digest = hashlib.sha256(canonical_raw(raw)).hexdigest()
    return f"okx:funding-rate:{to_okx_inst_id(symbol)}:{digest}"


def _failure(reason: str, **context: object) -> CoreError:
    return CoreError(
        ErrorCode.FEATURE_NOT_FOUND,
        "资金费报价不可用，不能以零成本替代。",
        reason=reason,
        endpoint=FUNDING_QUOTE_PATH,
        **context,
    )


class FundingQuoteAdapter:
    def __init__(
        self,
        store: FeatureStore,
        client: httpx.Client,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.store, self.client, self.clock = store, client, clock

    def collect(self, symbol: str) -> int:
        inst_id = to_okx_inst_id(symbol)
        try:
            response = self.client.get(FUNDING_QUOTE_URL, params={"instId": inst_id})
            known_at = self.clock()
            if known_at.tzinfo is None or known_at.utcoffset() is None:
                raise _failure("invalid_receipt_time")
            known_at = known_at.astimezone(UTC)
            response.raise_for_status()
        except httpx.HTTPError as error:
            context: dict[str, object] = {"exception_type": type(error).__name__}
            if isinstance(error, httpx.HTTPStatusError):
                context["status"] = error.response.status_code
            raise _failure("http_error", **context) from error
        try:
            payload: object = response.json()
            if not isinstance(payload, dict):
                raise ValueError("资金费响应须为对象。")
            envelope = cast(dict[str, object], payload)
            if envelope.get("code") != "0":
                raise _failure("api_error")
            items = envelope.get("data")
            if not isinstance(items, list) or len(cast(list[object], items)) != 1:
                raise ValueError("资金费响应须含唯一合约报价。")
            raw: object = cast(list[object], items)[0]
            if not isinstance(raw, dict):
                raise ValueError("资金费原件须为对象。")
            original = cast(dict[str, JsonValue], raw)
            data = funding_data(symbol, original)
            source_id = funding_source_id(symbol, original)
        except (ValueError, KeyError, TypeError, DecimalException, OverflowError) as error:
            raise _failure("invalid_quote") from error
        existing = self.store.get_features_as_of(symbol, known_at, ["funding_quote"])
        if any(row.source_id == source_id and row.known_at == known_at for row in existing):
            return 0
        return self.store.write_features(
            [Feature("funding_quote", symbol, known_at, data, source_id)]
        )
