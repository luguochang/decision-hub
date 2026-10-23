"""分钟HTTP与原件冻结；独立进程仅轻量采集，不借用长研究采集器。"""

import math
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import DecimalException
from uuid import uuid4

import httpx
from pydantic import TypeAdapter, ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.monitoring.evaluator_models import (
    EPOCH,
    MINUTE,
    MinuteObservation,
    minute_url,
)
from packages.core_v3.monitoring.minute_transport import MinuteTransport
from packages.core_v3.monitoring.models import MonitorModel, Symbol, canonical, digest
from packages.core_v3.monitoring.records import ObservationReference
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.state_machine import JsonValue
from packages.core_v3.symbols import to_okx_inst_id


def _missing(reason: str) -> CoreError:
    return CoreError(ErrorCode.FEATURE_NOT_FOUND, "最新完整分钟原件不可用。", reason=reason)


def _row(response: httpx.Response, tick: datetime) -> tuple[str, ...]:
    payload = TypeAdapter(dict[str, JsonValue]).validate_python(response.json(), strict=True)
    if payload.get("code") != "0":
        raise _missing("minute_api_error")
    rows = TypeAdapter(list[list[str]]).validate_python(payload.get("data"), strict=True)
    expected = str((tick - MINUTE - EPOCH) // timedelta(milliseconds=1))
    if any(len(row) != 9 for row in rows):
        raise _missing("minute_row_invalid")
    candidates = {tuple(row) for row in rows if row[0] == expected and row[8] == "1"}
    if len(candidates) != 1:
        raise _missing("latest_complete_minute_missing_or_conflicting")
    return next(iter(candidates))


class MinuteSource:
    def __init__(
        self,
        artifacts: ArtifactStore,
        cassettes: CassetteStore,
        transport_factory: Callable[[], httpx.AsyncBaseTransport],
        clock: Callable[[], datetime],
    ) -> None:
        self.artifacts, self.cassettes = artifacts, cassettes
        self.transport_factory, self.clock = transport_factory, clock
        self.last_cassette_id: str | None = None
        if artifacts.db_path != cassettes.db_path:
            raise ValueError("分钟原件与cassette必须使用同一显式数据库。")

    async def collect(
        self, symbol: Symbol, tick_at: datetime, *, timeout_seconds: float = 5
    ) -> MinuteObservation:
        tick = MonitorModel.utc_clock(tick_at)
        if (
            type(timeout_seconds) not in (int, float)
            or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 5
        ):
            raise ValueError("HTTP期限须为不超过5秒的严格正数。")
        url = minute_url(symbol, tick)
        cassette_id = f"monitor-minute:{symbol}:{tick.isoformat()}:{uuid4()}"
        self.last_cassette_id = cassette_id
        transport = MinuteTransport(
            self.cassettes, cassette_id, self.transport_factory(), timeout_seconds
        )
        try:
            async with httpx.AsyncClient(
                transport=transport,
                timeout=timeout_seconds,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                response = await client.get(url)
                known = MonitorModel.utc_clock(self.clock())
                response.raise_for_status()
                raw = _row(response, tick)
            source = f"okx:history-candles:{to_okx_inst_id(symbol)}:{digest(list(raw))}"
            observation = self.artifacts.put(
                canonical(list(raw)).encode(),
                source_id=source,
                source_uri=url,
                known_at=known,
                media_type="application/json",
            )
            reference = ObservationReference.from_observation(observation, event_at=tick)
            return MinuteObservation(symbol=symbol, raw=raw, reference=reference, source_uri=url)
        except (
            httpx.HTTPError,
            ValidationError,
            ValueError,
            TypeError,
            DecimalException,
            OverflowError,
        ) as error:
            raise _missing("minute_http_or_original_invalid") from error

    def restore(self, reference: ObservationReference, symbol: Symbol) -> MinuteObservation:
        observation = self.artifacts.get_observation(reference.observation_id)
        if observation is None or (
            observation.source_id,
            observation.known_at,
            observation.content_sha256,
        ) != (reference.source_id, reference.known_at, reference.content_sha256):
            raise CoreError(ErrorCode.REPLAY_MISMATCH, "监控分钟观察身份不一致。")
        try:
            raw = TypeAdapter(tuple[str, ...]).validate_json(
                self.artifacts.read(reference.content_sha256), strict=True
            )
            return MinuteObservation(
                symbol=symbol, raw=raw, reference=reference, source_uri=observation.source_uri
            )
        except (ValidationError, ValueError, TypeError, DecimalException, OverflowError) as error:
            raise CoreError(ErrorCode.REPLAY_MISMATCH, "监控分钟原件不一致。") from error
