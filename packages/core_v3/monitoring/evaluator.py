"""确定性分钟条件评估；输入缺失、断档或未知不冒充条件不成立。"""

from datetime import datetime
from decimal import Decimal, DecimalException
from typing import Literal

from pydantic import ValidationError

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.evaluator_models import MINUTE, MinuteObservation
from packages.core_v3.monitoring.models import (
    MonitorModel,
    MonitorView,
    PlanInvalidationCondition,
    PlanTrigger,
)
from packages.core_v3.monitoring.records import (
    ConditionEvaluation,
    ConditionLog,
    ObservationReference,
)

VERSION = "monitor-minute-v1"
type Result = Literal["match", "no_match", "unknown", "expired"]


def _result(
    checked: datetime,
    result: Result,
    reason: str | None,
    refs: tuple[ObservationReference, ...] = (),
) -> ConditionEvaluation:
    return ConditionEvaluation(
        result=result,
        checked_at=checked,
        reason=reason,
        observations=refs,
        evaluation_version=VERSION,
    )


def _expiry(view: MonitorView) -> datetime | None:
    expiry = view.revision.spec.expires_at
    condition = view.revision.spec.condition
    if isinstance(condition, (PlanTrigger, PlanInvalidationCondition)):
        value = (
            condition.trigger.expires_at
            if isinstance(condition, PlanTrigger)
            else condition.invalidation.expires_at
        )
        return value if expiry is None else min(expiry, value)
    return expiry


def _cross(
    view: MonitorView,
    current: MinuteObservation,
    previous: ConditionLog | None,
    old: MinuteObservation | None,
    checked: datetime,
    tick: datetime,
) -> ConditionEvaluation:
    condition = view.revision.spec.condition
    assert condition.kind == "price_crossing"
    ref = current.reference
    if ref.known_at < view.revision.created_at:
        return _result(checked, "unknown", "observation_before_revision")
    valid = (
        previous is not None
        and old is not None
        and (
            previous.monitor_id == view.revision.monitor_id
            and previous.revision == view.revision.revision
            and previous.evaluation.evaluation_version == VERSION
            and bool(previous.evaluation.observations)
            and previous.evaluation.observations[-1] == old.reference
            and old.symbol == current.symbol
            and old.reference.known_at >= view.revision.created_at
            and (
                previous.evaluation.result != "unknown"
                or previous.evaluation.reason == "gap_baseline_set"
            )
        )
    )
    if not valid or previous is None or old is None:
        return _result(checked, "no_match", "baseline_set", (ref,))
    if (
        previous.tick_at != tick - MINUTE
        or old.reference.event_at != ref.event_at - MINUTE
        or old.reference.known_at >= ref.known_at
    ):
        return _result(checked, "unknown", "gap_baseline_set", (ref,))
    before, after, threshold = (
        Decimal(old.price),
        Decimal(current.price),
        Decimal(condition.threshold),
    )
    matched = (
        before >= threshold > after
        if condition.direction == "below"
        else before <= threshold < after
    )
    return _result(checked, "match" if matched else "no_match", None, (old.reference, ref))


def _price(view: MonitorView, current: MinuteObservation, checked: datetime) -> ConditionEvaluation:
    condition, price = view.revision.spec.condition, Decimal(current.price)
    if condition.kind == "price_threshold":
        threshold = Decimal(condition.threshold)
        matched = {
            "lt": price < threshold,
            "le": price <= threshold,
            "gt": price > threshold,
            "ge": price >= threshold,
        }[condition.operator]
    elif condition.kind == "price_range":
        lower, upper = Decimal(condition.lower), Decimal(condition.upper)
        matched = (price >= lower if condition.lower_inclusive else price > lower) and (
            price <= upper if condition.upper_inclusive else price < upper
        )
    elif condition.kind == "plan_trigger":
        value = condition.trigger
        lower, upper = Decimal(value.lower_price), Decimal(value.upper_price)
        matched = (
            checked >= value.valid_from
            and (price >= lower if value.lower_inclusive else price > lower)
            and (price <= upper if value.upper_inclusive else price < upper)
        )
    elif condition.kind == "plan_invalidation":
        value = condition.invalidation
        matched = (
            price <= Decimal(value.stop_price)
            if value.stop_operator == "le"
            else price >= Decimal(value.stop_price)
        )
    else:
        return _result(checked, "unknown", "unsupported_condition")
    return _result(checked, "match" if matched else "no_match", None, (current.reference,))


def evaluate(
    view: MonitorView,
    *,
    tick_at: datetime,
    checked_at: datetime,
    current: MinuteObservation | None = None,
    previous: ConditionLog | None = None,
    previous_observation: MinuteObservation | None = None,
    reason: str = "minute_missing",
) -> ConditionEvaluation:
    view = MonitorView.model_validate(view.model_dump(mode="python", warnings="error"))
    tick, checked = MonitorModel.utc_clock(tick_at), MonitorModel.utc_clock(checked_at)
    if tick.second or tick.microsecond or not tick <= checked < tick + MINUTE:
        return _result(checked, "unknown", "tick_not_current")
    expiry = _expiry(view)
    if expiry is not None and checked >= expiry:
        return _result(checked, "expired", None)
    condition = view.revision.spec.condition
    if condition.kind == "time_reached":
        return _result(checked, "match" if checked >= condition.at else "no_match", None)
    if condition.kind in ("event_phase", "metric_threshold"):
        return _result(
            checked,
            "unknown",
            "event_source_not_connected"
            if condition.kind == "event_phase"
            else "unsupported_metric",
        )
    if current is None:
        return _result(checked, "unknown", reason)
    try:
        current = MinuteObservation.model_validate(
            current.model_dump(mode="python", warnings="error")
        )
        if previous is not None:
            previous = ConditionLog.model_validate(
                previous.model_dump(mode="python", warnings="error")
            )
        if previous_observation is not None:
            previous_observation = MinuteObservation.model_validate(
                previous_observation.model_dump(mode="python", warnings="error")
            )
    except (ValidationError, ValueError, TypeError, CoreError, DecimalException, OverflowError):
        return _result(checked, "unknown", "invalid_minute_original")
    if (
        current.symbol != view.revision.spec.symbol
        or current.reference.event_at != tick
        or current.reference.known_at >= checked
    ):
        return _result(checked, "unknown", "minute_identity_or_clock_invalid")
    if condition.kind == "price_crossing":
        return _cross(view, current, previous, previous_observation, checked, tick)
    return _price(view, current, checked)
