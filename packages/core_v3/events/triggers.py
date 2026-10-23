"""先持久意图再调用注入幂等 sink；ACK 不明后只对账，不重发。"""

import sqlite3
from datetime import datetime, timedelta

from packages.core_v3.events.eligibility import (
    bound_event,
    make_intent,
    verify_original_intent,
    verify_sources,
)
from packages.core_v3.events.models import CalendarEventView
from packages.core_v3.events.proof import mismatch
from packages.core_v3.events.storage import EventStore
from packages.core_v3.events.trigger_models import (
    EventRequestSink,
    EventResearchIntent,
    EventSinkReceipt,
    EventSymbol,
    EventTriggerPolicy,
    EventTriggerRecord,
    logical_trigger_id,
)
from packages.core_v3.events.trigger_storage import TriggerStore, append, history
from packages.core_v3.feature_store.calendar_sources import unavailable
from packages.core_v3.feature_store.consensus_models import utc
from packages.core_v3.horizons import Horizon


class EventTriggerEngine:
    def __init__(
        self, events: EventStore, policy: EventTriggerPolicy, sink: EventRequestSink
    ) -> None:
        try:
            self.policy = EventTriggerPolicy.model_validate(
                policy.model_dump(mode="python", warnings="error")
            )
        except (ValueError, TypeError):
            raise unavailable("invalid_event_trigger_policy") from None
        self.events, self.sink = events, sink
        self.states = TriggerStore(events.db_path)

    def history(self, trigger_id: str) -> tuple[EventTriggerRecord, ...]:
        return self.states.history(trigger_id)

    def all_history(self) -> tuple[EventTriggerRecord, ...]:
        return self.states.all_history()

    def plan_due(self, now: datetime) -> tuple[EventResearchIntent, ...]:
        cutoff = utc(now)
        result: list[EventResearchIntent] = []
        with self.states.locked() as db:
            verify_sources(self.events, self.policy, cutoff)
            for event_id in self.events.event_ids():
                view = self.events.read_as_of(event_id, cutoff)
                if view is None or not bound_event(view, self.policy):
                    continue
                for symbol in self.policy.symbols:
                    for horizon in self.policy.horizons:
                        item = self._reserve(db, view, symbol, horizon, cutoff)
                        if item is not None:
                            result.append(item)
        return tuple(result)

    def _reserve(
        self,
        db: sqlite3.Connection,
        view: CalendarEventView,
        symbol: EventSymbol,
        horizon: Horizon,
        now: datetime,
    ) -> EventResearchIntent | None:
        trigger_id = logical_trigger_id(
            view.schedule.event_id, symbol, horizon, self.policy.policy_id
        )
        prior = history(db, trigger_id)
        if prior and prior[-1].intent.policy != self.policy:
            raise mismatch("event_policy_identity_conflict")
        if any(r.state.status in {"armed", "unknown", "acknowledged"} for r in prior):
            return None
        last = prior[-1] if prior else None
        if view.schedule.status != "scheduled":
            if last and last.state.status == "pending":
                append(db, last.intent, "cancelled", now, reason="calendar_not_scheduled")
            return None
        if view.schedule.scheduled_at is None or view.schedule.precision != "exact":
            return None
        template = make_intent(view, self.policy, symbol, horizon, 1, now)
        changed = (
            last is not None and last.intent.event_revision_hash != view.revision.revision_hash
        )
        if changed and last is not None and last.state.status != "superseded":
            append(db, last.intent, "superseded", now, reason="calendar_revision_changed")
            last = history(db, template.trigger_id)[-1]
        remaining = template.target_start - now
        if now < template.due_at:
            return None
        if last and not changed and last.state.status == "pending":
            if remaining >= timedelta(hours=24):
                return last.intent
            append(db, last.intent, "skipped_late", now, reason="less_than_24h")
            return None
        if last and not changed and last.state.status != "superseded":
            return None
        generation = 1 if last is None else last.intent.generation + 1
        intent = make_intent(view, self.policy, symbol, horizon, generation, now)
        status = (
            "pending" if timedelta(hours=24) <= remaining <= timedelta(hours=72) else "skipped_late"
        )
        append(db, intent, status, now, reason=None if status == "pending" else "outside_24_to_72h")
        return intent if status == "pending" else None

    async def dispatch(self, trigger_id: str, now: datetime) -> EventTriggerRecord:
        cutoff = utc(now)
        with self.states.locked() as db:
            records = history(db, trigger_id)
            if not records:
                raise unavailable("event_trigger_not_found")
            current = records[-1]
            if current.intent.policy != self.policy:
                raise mismatch("event_policy_identity_conflict")
            verify_original_intent(self.events, current.intent)
            if current.state.status == "acknowledged":
                return current
            observing = any(r.state.status in {"armed", "unknown"} for r in records)
            if not observing:
                self._before_send(current, cutoff)
                current = append(db, current.intent, "armed", cutoff)
        if observing:
            receipt = await self.sink.lookup(current.intent.request_id)
            return current if receipt is None else self._ack(current.intent, receipt, cutoff)
        try:
            receipt = await self.sink.submit(current.intent)
        except BaseException:
            with self.states.locked() as db:
                if history(db, trigger_id)[-1].state.status == "armed":
                    append(db, current.intent, "unknown", cutoff, reason="sink_ack_unknown")
            raise
        return self._ack(current.intent, receipt, cutoff)

    def _before_send(self, current: EventTriggerRecord, now: datetime) -> None:
        if current.state.status != "pending":
            raise unavailable("event_trigger_not_pending")
        verify_sources(self.events, self.policy, now)
        latest = self.events.read_as_of(current.intent.event_id, now)
        if (
            latest is None
            or latest.revision.revision_hash != current.intent.event_revision_hash
            or latest.schedule.status != "scheduled"
            or not bound_event(latest, self.policy)
        ):
            raise mismatch("event_intent_superseded")
        remaining = current.intent.target_start - now
        if now < current.intent.due_at or not timedelta(hours=24) <= remaining <= timedelta(
            hours=72
        ):
            raise unavailable("event_trigger_outside_window")

    def _ack(
        self, intent: EventResearchIntent, receipt: EventSinkReceipt, now: datetime
    ) -> EventTriggerRecord:
        checked = EventSinkReceipt.model_validate(
            receipt.model_dump(mode="python", warnings="error")
        )
        with self.states.locked() as db:
            records = history(db, intent.trigger_id)
            if records[-1].state.status == "acknowledged":
                if records[-1].state.receipt != checked:
                    raise mismatch("event_sink_conflicting_receipt")
                return records[-1]
            return append(db, intent, "acknowledged", now, receipt=checked)
