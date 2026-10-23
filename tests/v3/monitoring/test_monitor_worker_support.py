from dataclasses import dataclass
from datetime import datetime, timedelta

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.monitoring.evaluator_models import MinuteObservation
from packages.core_v3.monitoring.models import Symbol
from packages.core_v3.monitoring.records import ObservationReference
from packages.core_v3.monitoring.storage import MonitorStore

from .test_checks import NOW
from .test_evaluator_support import point


@dataclass
class Clock:
    now: datetime = NOW + timedelta(seconds=5)
    elapsed: float = 0

    def read(self) -> datetime:
        return self.now

    def monotonic(self) -> float:
        return self.elapsed


class Source:
    def __init__(self, store: MonitorStore, prices: dict[int, str | None]):
        self.store, self.prices = store, prices
        self.calls: list[tuple[Symbol, datetime]] = []

    async def collect(
        self, symbol: Symbol, tick_at: datetime, *, timeout_seconds: float = 5
    ) -> MinuteObservation:
        self.calls.append((symbol, tick_at))
        minute = int((tick_at - NOW).total_seconds() // 60)
        price = self.prices.get(minute)
        if price is None:
            raise CoreError(ErrorCode.FEATURE_NOT_FOUND, "合成缺失")
        return point(self.store, minute, price, symbol=symbol)

    def restore(self, reference: ObservationReference, symbol: Symbol) -> MinuteObservation:
        minute = int((reference.event_at - NOW).total_seconds() // 60)
        price = self.prices[minute]
        assert price is not None
        result = point(self.store, minute, price, symbol=symbol)
        assert result.reference == reference
        return result
