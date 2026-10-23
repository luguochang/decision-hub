"""来源新鲜度按声明的来源、覆盖范围和发布身份核验，不拿缓存最大时间代替。"""

from datetime import datetime, timedelta

from packages.core_v3.events.models import CalendarEventView
from packages.core_v3.events.proof import mismatch
from packages.core_v3.events.storage import EventStore
from packages.core_v3.events.trigger_models import (
    EventResearchIntent,
    EventSymbol,
    EventTriggerPolicy,
)
from packages.core_v3.feature_store.calendar_sources import unavailable
from packages.core_v3.horizons import Horizon, horizon_hours


def verify_sources(store: EventStore, policy: EventTriggerPolicy, now: datetime) -> None:
    if policy.known_at >= now:
        raise unavailable("event_policy_not_known")
    for rule in policy.sources:
        rows = [f for f in store.fetches(rule.source_id) if f.received_at < now]
        if not rows:
            raise unavailable("calendar_source_not_known")
        latest_time = max(f.received_at for f in rows)
        latest = [f for f in rows if f.received_at == latest_time]
        if len(latest) != 1 or not latest[0].complete:
            raise unavailable("calendar_latest_source_failed")
        fetch = latest[0]
        bindings = {b.release_key: b for b in fetch.source.bindings}
        if (
            fetch.source.source_uri != rule.source_uri
            or fetch.source.coverage_start > rule.coverage_start
            or fetch.source.coverage_end < rule.coverage_end
            or not set(rule.release_keys) <= set(bindings)
            or {bindings[key].family for key in rule.release_keys} != set(rule.families)
            or fetch.source.configured_at >= now
            or fetch.source.timezone_policy.known_at >= now
            or now - fetch.received_at > timedelta(seconds=rule.max_age_seconds)
        ):
            raise unavailable("calendar_source_coverage_or_freshness_invalid")


def bound_event(view: CalendarEventView, policy: EventTriggerPolicy) -> bool:
    for rule in policy.sources:
        schedule = view.schedule
        if (
            schedule.source_id == rule.source_id
            and schedule.binding.release_key in rule.release_keys
            and schedule.binding.family in rule.families
            and rule.coverage_start <= schedule.local_date <= rule.coverage_end
        ):
            return True
    return False


def make_intent(
    view: CalendarEventView,
    policy: EventTriggerPolicy,
    symbol: EventSymbol,
    horizon: Horizon,
    generation: int,
    now: datetime,
) -> EventResearchIntent:
    target = view.schedule.scheduled_at
    if target is None or view.observation.known_at >= now or policy.known_at >= now:
        raise unavailable("event_time_or_knowledge_unknown")
    return EventResearchIntent(
        generation=generation,
        event_id=view.schedule.event_id,
        event_revision_hash=view.revision.revision_hash,
        event_observation_id=view.observation.observation_id,
        source_id=view.schedule.source_id,
        symbol=symbol,
        horizon=horizon,
        policy=policy,
        target_start=target,
        target_end=target + timedelta(hours=horizon_hours(horizon)),
        due_at=target - timedelta(hours=policy.lead_hours),
        planned_at=now,
    )


def verify_original_intent(store: EventStore, intent: EventResearchIntent) -> None:
    view = next(
        (
            item
            for item in store.observations(intent.event_id)
            if item.observation.observation_id == intent.event_observation_id
            and item.observation.known_at < intent.planned_at
        ),
        None,
    )
    if view is None or not bound_event(view, intent.policy):
        raise mismatch("event_intent_original_missing")
    if (
        view.revision.revision_hash != intent.event_revision_hash
        or view.observation.observation_id != intent.event_observation_id
        or make_intent(
            view, intent.policy, intent.symbol, intent.horizon, intent.generation, intent.planned_at
        )
        != intent
    ):
        raise mismatch("event_intent_original_mismatch")
