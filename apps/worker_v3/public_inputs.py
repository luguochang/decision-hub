"""研究前按明确窗口收取公开原件，每个受理请求使用独立录制段。"""

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from threading import Lock
from typing import cast
from uuid import uuid4

import httpx

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.funding_adapter import FundingQuoteAdapter
from packages.core_v3.feature_store.okx_adapter import CANDLES, FUNDING, OKXAdapter
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.base_rate_models import base_rate_config
from packages.core_v3.forecast.input_models import minute_reference
from packages.core_v3.horizons import horizon_hours, parse_horizon
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore, RecordingTransport
from packages.core_v3.research.prepared import PreparedFeature
from packages.core_v3.research.request_queue import ResearchRequest
from packages.core_v3.research.web_evidence import WebEvidenceCollector
from packages.core_v3.research.web_search import BingRssWebSearcher


def _missing(reason: str) -> CoreError:
    return CoreError(ErrorCode.FEATURE_NOT_FOUND, "公开输入未达到事前冻结要求。", reason=reason)


class PacedPublicTransport(httpx.BaseTransport):
    """公开请求起点至少间隔 0.11s；限速只等待，不重试原请求。"""

    def __init__(
        self,
        transport: httpx.BaseTransport,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.transport, self.clock, self.sleep = transport, clock, sleep
        self._last_start: float | None = None
        self._lock = Lock()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        with self._lock:
            if self._last_start is not None:
                delay = 0.11 - (self.clock() - self._last_start)
                if delay > 0:
                    self.sleep(delay)
            self._last_start = self.clock()
            return self.transport.handle_request(request)

    def close(self) -> None:
        self.transport.close()


class FreshReceipts:
    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.times: dict[tuple[str, str], set[datetime]] = {}
        self.clock = clock

    def observe(self, response: httpx.Response) -> None:
        response.read()
        if not response.is_success or response.request.url.host != "www.okx.com":
            return
        try:
            payload: object = response.json()
        except ValueError:
            return
        if isinstance(payload, dict):
            envelope = cast(dict[str, object], payload)
            data = envelope.get("data")
            if envelope.get("code") == "0" and isinstance(data, list):
                key = response.request.url.path, response.request.url.params.get("bar", "")
                observed = self.times.setdefault(key, set())
                received = self.clock()
                for raw in cast(list[object], data):
                    timestamp = self._time(raw, key, received)
                    if timestamp is not None:
                        observed.add(timestamp)

    @staticmethod
    def _time(raw: object, key: tuple[str, str], received: datetime) -> datetime | None:
        value: object = None
        if key == (FUNDING, "") and isinstance(raw, dict):
            value = cast(dict[str, object], raw).get("fundingTime")
        elif key == (CANDLES, "1m") and isinstance(raw, list):
            candle = cast(list[object], raw)
            if len(candle) == 9 and candle[8] == "1":
                value = candle[0]
        if isinstance(value, str) and value.isascii() and value.isdecimal():
            try:
                opened = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(value))
                if key == (CANDLES, "1m") and opened + timedelta(minutes=1) > received:
                    return None
                return opened
            except (ValueError, OverflowError):
                pass
        return None

    def require_funding(self, start: datetime, end: datetime) -> None:
        if not any(start <= value < end for value in self.times.get((FUNDING, ""), set())):
            raise _missing("fresh_public_input_missing")

    def require_minute(self, completed: datetime) -> None:
        expected = completed.replace(second=0, microsecond=0) - timedelta(minutes=1)
        if expected not in self.times.get((CANDLES, "1m"), set()):
            raise _missing("fresh_public_input_missing")


def hourly_start(
    features: FeatureStore, symbol: str, now: datetime, *, horizon: str = "4h"
) -> datetime:
    end = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    config = base_rate_config(parse_horizon(horizon))
    start = end - timedelta(days=config.window_days, hours=config.warmup_hours)
    existing: set[datetime] = set()
    for row in features.get_features_as_of(symbol, now, ["kline_1h"]):
        value = row.data.get("event_time")
        if not isinstance(value, str):
            raise _missing("hourly_event_time_missing")
        opened = datetime.fromisoformat(value)
        if opened.utcoffset() is None:
            raise _missing("hourly_event_time_invalid")
        opened = opened.astimezone(UTC)
        if opened + timedelta(hours=1) <= row.known_at:
            existing.add(opened)
    cursor = start
    while cursor < end and cursor in existing:
        cursor += timedelta(hours=1)
    return cursor


def require_latest_minute(features: FeatureStore, symbol: str, now: datetime) -> None:
    rows = features.get_features_as_of(symbol, now, ["kline_1m"])
    expected = now.astimezone(UTC).replace(second=0, microsecond=0)
    for item in reversed(rows):
        opened = item.data.get("event_time")
        if not isinstance(opened, str):
            continue
        if datetime.fromisoformat(opened) + timedelta(minutes=1) == expected:
            prepared = PreparedFeature.model_validate(
                {
                    "feature_type": item.feature_type,
                    "symbol": item.symbol,
                    "known_at": item.known_at,
                    "data": item.data,
                    "source_id": item.source_id,
                }
            )
            minute_reference(prepared, "")
            return
    raise _missing("latest_complete_minute_missing")


class PublicInputCollector:
    def __init__(
        self,
        features: FeatureStore,
        artifacts: ArtifactStore,
        cassettes: CassetteStore,
        transport_factory: Callable[[], httpx.BaseTransport],
        clock: Callable[[], datetime],
    ) -> None:
        self.features, self.artifacts, self.cassettes = features, artifacts, cassettes
        self.transport_factory, self.clock = transport_factory, clock

    async def __call__(self, request: ResearchRequest) -> None:
        if request.horizon not in ("4h", "24h", "72h"):
            raise _missing("unsupported_runtime_horizon")
        cassette_id = f"public-inputs:{request.request_id}:{uuid4()}"
        recorded = RecordingTransport(self.cassettes, cassette_id, self.transport_factory())
        fresh = FreshReceipts(self.clock)
        with httpx.Client(
            transport=recorded,
            timeout=30,
            trust_env=False,
            event_hooks={"response": [fresh.observe]},
        ) as client:
            adapter = OKXAdapter(self.features, client, self.clock)
            now = self.clock()
            start = hourly_start(self.features, request.symbol, now, horizon=request.horizon)
            end = now.replace(minute=0, second=0, microsecond=0)
            if start < end:
                adapter.collect_hourly_klines(request.symbol, start, now)
            if (
                hourly_start(self.features, request.symbol, self.clock(), horizon=request.horizon)
                < end
            ):
                raise _missing("hourly_training_coverage_missing")
            now = self.clock()
            funding_hours = max(24, horizon_hours(parse_horizon(request.horizon)))
            funding_start = now - timedelta(hours=funding_hours)
            adapter.collect_funding_rates(request.symbol, funding_start, now)
            fresh.require_funding(funding_start, now)
            adapter.collect_open_interest(request.symbol)
            FundingQuoteAdapter(self.features, client, self.clock).collect(request.symbol)
            await WebEvidenceCollector(
                self.features, self.artifacts, BingRssWebSearcher(client), self.clock
            ).collect(request.symbol, f"{request.symbol} market funding open interest latest news")
            now = self.clock()
            adapter.collect_klines(request.symbol, now - timedelta(hours=24), now)
            fresh.require_minute(now)
            latest = self.clock()
            adapter.collect_klines(request.symbol, latest - timedelta(minutes=2), latest)
            fresh.require_minute(self.clock())
            require_latest_minute(self.features, request.symbol, self.clock())
            kinds = ["funding_rate", "oi", "funding_quote", "web_search"]
            present = {
                item.feature_type
                for item in self.features.get_features_as_of(request.symbol, self.clock(), kinds)
            }
            if present != set(kinds):
                raise _missing("current_public_input_missing")
