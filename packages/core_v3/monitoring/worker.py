"""独立监控进程的单分钟周期；研究执行和通知不在此循环中。"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.evaluator import VERSION, evaluate
from packages.core_v3.monitoring.evaluator_models import MINUTE, MinuteObservation, MonitorPolicy
from packages.core_v3.monitoring.followup_dispatch import FollowupDispatcher
from packages.core_v3.monitoring.models import MonitorModel, MonitorView, Symbol
from packages.core_v3.monitoring.records import ConditionEvaluation, ObservationReference
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.research.request_queue import RequestStore
from packages.core_v3.research.run_lock import run_lock

LEADER_KEY = "worker:condition-monitors:v1"
logger = logging.getLogger(__name__)


class MinuteProvider(Protocol):
    async def collect(
        self, symbol: Symbol, tick_at: datetime, *, timeout_seconds: float = 5
    ) -> MinuteObservation: ...

    def restore(self, reference: ObservationReference, symbol: Symbol) -> MinuteObservation: ...


@dataclass(frozen=True)
class TickResult:
    tick_at: datetime
    committed: int
    skipped: int
    errors: int
    followups: int


def next_due(now: datetime) -> datetime:
    now = MonitorModel.utc_clock(now)
    due = now.replace(second=5, microsecond=0)
    return due if due > now else due + MINUTE


class MonitorWorker:
    def __init__(
        self,
        store: MonitorStore,
        source: MinuteProvider,
        *,
        requests: RequestStore | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.store, self.source, self.clock = store, source, clock
        self.monotonic, self.sleep = monotonic, sleep
        self.policy = MonitorPolicy()
        self.followups = None if requests is None else FollowupDispatcher(store, requests)
        self.stopping = False

    def stop(self) -> None:
        self.stopping = True

    async def _collect(
        self, views: tuple[MonitorView, ...], tick: datetime
    ) -> dict[Symbol, MinuteObservation]:
        symbols: list[Symbol] = sorted(
            {
                view.revision.spec.symbol
                for view in views
                if view.revision.spec.condition.kind
                in (
                    "price_threshold",
                    "price_range",
                    "price_crossing",
                    "plan_trigger",
                    "plan_invalidation",
                )
            }
        )
        deadline = self.monotonic() + self.policy.collection_budget_seconds
        result: dict[Symbol, MinuteObservation] = {}
        for symbol in symbols:
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                break
            try:
                result[symbol] = await self.source.collect(
                    symbol,
                    tick,
                    timeout_seconds=min(float(self.policy.request_timeout_seconds), remaining),
                )
            except CoreError as error:
                logger.warning(
                    "monitor_minute_unavailable",
                    extra={"symbol": symbol, "error_code": error.code.value},
                )
        return result

    def _evaluate(
        self, view: MonitorView, tick: datetime, current: MinuteObservation | None
    ) -> ConditionEvaluation:
        if view.revision.spec.source_report is not None:
            try:
                self.store.validate_source(view.revision.spec)
            except CoreError:
                return ConditionEvaluation(
                    result="unknown",
                    checked_at=self.clock(),
                    reason="source_report_unavailable",
                    evaluation_version=VERSION,
                )
        previous = self.store.latest_log(view.revision.monitor_id)
        old = None
        if view.revision.spec.condition.kind == "price_crossing" and previous is not None:
            refs = previous.evaluation.observations
            if refs and previous.revision == view.revision.revision:
                try:
                    old = self.source.restore(refs[-1], view.revision.spec.symbol)
                except CoreError:
                    return evaluate(
                        view,
                        tick_at=tick,
                        checked_at=self.clock(),
                        reason="previous_original_invalid",
                    )
        return evaluate(
            view,
            tick_at=tick,
            checked_at=self.clock(),
            current=current,
            previous=previous,
            previous_observation=old,
        )

    async def tick_once(self, tick_at: datetime) -> TickResult:
        tick = MonitorModel.utc_clock(tick_at)
        now = MonitorModel.utc_clock(self.clock())
        if tick.second or tick.microsecond or now < tick + timedelta(seconds=5):
            raise ValueError("监控周期必须在UTC整分钟后5秒或更晚检查。")
        pending: list[MonitorView] = []
        committed = skipped = errors = 0
        for view in self.store.list_active():
            identity = view.revision.monitor_id
            previous = self.store.latest_log(identity)
            if self.store.get_check(identity, view.revision.revision, tick) is not None or (
                previous is not None and previous.tick_at >= tick
            ):
                skipped += 1
            else:
                pending.append(view)
        current = await self._collect(tuple(pending), tick) if now < tick + MINUTE else {}
        for view in pending:
            try:
                value = self._evaluate(view, tick, current.get(view.revision.spec.symbol))
                self.store.record_check(
                    view.revision.monitor_id,
                    revision=view.revision.revision,
                    generation=view.generation,
                    tick_at=tick,
                    evaluation=value,
                )
                committed += 1
            except CoreError as error:
                errors += 1
                logger.warning(
                    "monitor_check_rejected",
                    extra={"monitor_id": view.revision.monitor_id, "error_code": error.code.value},
                )
        followups = 0 if self.followups is None else self.followups.dispatch()
        return TickResult(tick, committed, skipped, errors, followups)

    async def run_forever(self) -> None:
        with run_lock(self.store.db_path, LEADER_KEY):
            now = MonitorModel.utc_clock(self.clock())
            if now.second >= self.policy.grace_seconds and not self.stopping:
                await self.tick_once(now.replace(second=0, microsecond=0))
            while not self.stopping:
                due = next_due(self.clock())
                deadline = self.monotonic() + max(0, (due - self.clock()).total_seconds())
                while not self.stopping and self.monotonic() < deadline:
                    await self.sleep(min(1, max(0, deadline - self.monotonic())))
                if self.stopping:
                    break
                # Waking late starts only the current minute; no historic synthetic ticks.
                now = MonitorModel.utc_clock(self.clock())
                if now.second >= self.policy.grace_seconds:
                    await self.tick_once(now.replace(second=0, microsecond=0))
