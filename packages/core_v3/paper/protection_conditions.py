"""只从完整bar和明确时点计算退出候选，持久服务仍须核原件与归属。"""

from datetime import datetime, timedelta

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper.execution_models import InstrumentSpec, PaperBar
from packages.core_v3.paper.execution_policy import protective_candidates
from packages.core_v3.paper.instrument import validate_price
from packages.core_v3.paper.models import number, utc
from packages.core_v3.paper.protection_models import (
    PRIORITY,
    ProtectionCondition,
    ProtectionDecision,
    ProtectionReason,
    ProtectionRules,
)


def _checked_rules(
    supplied: ProtectionRules, spec: InstrumentSpec, now: datetime
) -> ProtectionRules:
    rules = ProtectionRules.model_validate(supplied.model_dump(mode="python", warnings="error"))
    instrument = InstrumentSpec.model_validate(spec.model_dump(mode="python", warnings="error"))
    if (
        (rules.symbol, rules.instrument_observation_id)
        != (instrument.symbol, instrument.artifact_observation_id)
        or instrument.known_at > rules.activation_at
        or now < rules.activation_at
    ):
        raise ValueError("保护合约关联或已发生的激活时点不一致。")
    for value in (
        rules.entry_price,
        rules.stop_price,
        rules.take_profit_price,
        rules.invalidation_price,
    ):
        if value is not None:
            validate_price(instrument, value)
    return rules


def _bar_at_cursor(
    rules: ProtectionRules, supplied: PaperBar | None, now: datetime, cursor: datetime | None
) -> tuple[PaperBar | None, datetime | None, str]:
    floor = rules.activation_at.replace(second=0, microsecond=0)
    first = floor if floor == rules.activation_at else floor + timedelta(minutes=1)
    if cursor is not None:
        cursor = utc(cursor)
        if cursor.second or cursor.microsecond or not first + timedelta(minutes=1) <= cursor <= now:
            raise ValueError("保护游标必须是已完整处理且当时已知的UTC分钟边界。")
    if supplied is None:
        return None, cursor, "price_source_unavailable"
    bar = PaperBar.model_validate(supplied.model_dump(mode="python", warnings="error"))
    if bar.symbol != rules.symbol or bar.known_at > now:
        raise CoreError(
            ErrorCode.FEATURE_NOT_FOUND,
            "保护行情标的或真实收取时点不合法。",
            reason="protection_bar_unknown",
        )
    expected = first if cursor is None else cursor
    if bar.open_at < expected:
        return None, cursor, "before_activation_or_already_observed"
    if bar.open_at > expected:
        raise CoreError(
            ErrorCode.FEATURE_NOT_FOUND,
            "保护行情缺少首个未处理完整分钟，不能跳过。",
            reason="protection_bar_gap",
        )
    return bar, bar.close_at, "complete_bar_observed"


def _condition(identifier: str, kind: str, met: bool | None, reason: str) -> ProtectionCondition:
    return ProtectionCondition.model_validate(
        {
            "condition_id": identifier,
            "kind": kind,
            "state": "unknown" if met is None else "met" if met else "unmet",
            "reason": reason,
        }
    )


def _prices(rules: ProtectionRules, bar: PaperBar | None, reason: str) -> list[ProtectionCondition]:
    stop, target, invalidation = None, None, None
    if bar is not None:
        touches = protective_candidates(
            side=rules.side,
            stop_price=rules.stop_price,
            take_profit_price=rules.take_profit_price,
            bar=bar,
        )
        stop = touches.choice == "stop"
        target = touches.choice == "take_profit" or touches.ambiguous
        if rules.invalidation_price is not None:
            invalidation = (
                number(bar.raw[2]) >= number(rules.invalidation_price)
                if rules.invalidation_operator == "ge"
                else number(bar.raw[3]) <= number(rules.invalidation_price)
            )
    result = [_condition("stop", "stop", stop, reason)]
    if rules.invalidation_price is not None:
        result.append(_condition("invalidation:price", "invalidation", invalidation, reason))
    result.append(_condition("take_profit", "take_profit", target, reason))
    return result


def _times(rules: ProtectionRules, now: datetime) -> list[ProtectionCondition]:
    conditions: list[ProtectionCondition] = []
    if rules.invalidate_at is not None:
        conditions.append(
            _condition(
                "invalidation:time",
                "invalidation",
                now >= rules.invalidate_at,
                "explicit_time_boundary",
            )
        )
    conditions.extend(
        _condition(
            f"invalidation:unsupported:{index}", "invalidation", None, "unsupported_invalidation"
        )
        for index, _ in enumerate(rules.unsupported_invalidations)
    )
    conditions.append(
        _condition("expiry", "expiry", now >= rules.held_expires_at, "explicit_held_expiry")
    )
    return conditions


def _price_or_time(
    rules: ProtectionRules,
    bar: PaperBar | None,
    now: datetime,
    cursor: datetime | None,
    timed: list[ProtectionCondition],
) -> tuple[PaperBar | None, datetime | None, str]:
    try:
        return _bar_at_cursor(rules, bar, now, cursor)
    except CoreError as error:
        reason = error.context.get("reason")
        if (
            error.code is not ErrorCode.FEATURE_NOT_FOUND
            or reason not in ("protection_bar_gap", "protection_bar_unknown")
            or not any(row.state == "met" for row in timed)
        ):
            raise
        # 价格不可用须显式保留；已发生的独立时间退出不应随其丢失。
        return None, cursor, str(reason)


def evaluate_protection(
    supplied: ProtectionRules,
    instrument: InstrumentSpec,
    *,
    bar: PaperBar | None,
    as_of: datetime,
    cursor_close_at: datetime | None,
) -> ProtectionDecision:
    now = utc(as_of)
    rules = _checked_rules(supplied, instrument, now)
    timed = _times(rules, now)
    selected, next_cursor, reason = _price_or_time(rules, bar, now, cursor_close_at, timed)
    conditions = _prices(rules, selected, reason) + timed
    observed = {row.kind for row in conditions if row.state == "met"}
    hits: tuple[ProtectionReason, ...] = tuple(kind for kind in PRIORITY if kind in observed)
    action = (
        "wait"
        if not hits
        else "overdue"
        if now >= rules.exit_order_valid_until
        else "exit_candidate"
    )
    return ProtectionDecision(
        rules_sha256=rules.sha256,
        as_of=now,
        exit_order_valid_until=rules.exit_order_valid_until,
        conditions=tuple(conditions),
        hits=hits,
        choice=hits[0] if hits else None,
        action=action,
        bar_observation_id=None if selected is None else selected.artifact_observation_id,
        next_cursor_close_at=next_cursor,
        ambiguous_stop_first="stop" in observed and "take_profit" in observed,
    )
