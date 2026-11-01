"""Current production feature/rule semantics, with historical permissions unavailable."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast

from packages.kernel.decision_hub_kernel.application.positioning_features import (
    PositioningFeaturesV1,
)
from packages.kernel.decision_hub_kernel.application.positioning_live import (
    current_baseline,
    current_threshold,
)
from packages.kernel.decision_hub_kernel.application.positioning_risk_rules import (
    evaluate_positioning_condition,
    protection_message,
)
from packages.kernel.decision_hub_kernel.ports.positioning_risk import (
    PositioningRiskConditionV1,
    PositioningRiskInputV1,
)

RULES = (
    "crowding.long.high",
    "crowding.short.high",
    "deleverage.done",
    "vol.compression",
    "liquidation.spike",
    "data.stale",
)
STATES = {
    "crowding.long.high": "A",
    "crowding.short.high": "B",
    "deleverage.done": "C",
    "vol.compression": "D",
}


@dataclass
class Episode:
    active: bool = False
    streak: int = 0
    last_bar: datetime | None = None
    last_alert: datetime | None = None

    def step(
        self,
        rule: PositioningRiskConditionV1,
        truth: str,
        now: datetime,
        bar: datetime | None,
        *,
        reversal: bool = False,
        reason: str | None = None,
    ) -> bool:
        if bar is not None and self.last_bar is not None and bar < self.last_bar:
            self.streak = 0
            return False
        if truth not in ("true", "false"):
            if reason != "positioning_hysteresis_hold":
                self.streak = 0
            return False
        new = bar is not None and (self.last_bar is None or bar > self.last_bar)
        if new:
            self.streak = self.streak + 1 if truth == "true" else 0
            self.last_bar = bar
        if truth == "false":
            self.active = False
            return False
        if not new or self.active or (not reversal and self.streak < rule.confirmation_count):
            return False
        if (
            not reversal
            and self.last_alert
            and (now - self.last_alert).total_seconds() < (rule.cooldown_seconds)
        ):
            return False
        self.active, self.last_alert = True, now
        return True


def probabilities(minutes: dict[datetime, float], hours: dict[datetime, float], as_of: datetime):
    theta = current_threshold(minutes, as_of=as_of)
    base = current_baseline(hours, as_of=as_of, theta=theta) if theta is not None else None
    return base, theta


def evaluate_tick(
    symbol: str, f: PositioningFeaturesV1, base: dict[str, float] | None, theta: float | None
) -> dict[str, Any]:
    values = {
        "symbol": symbol,
        "as_of": f.as_of.isoformat(),
        "features": f.values,
        "probabilities": base,
        "theta": theta,
    }
    digest = hashlib.sha256(
        json.dumps(values, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()
    sample = PositioningRiskInputV1(
        scope_id="positioning:" + symbol,
        as_of=f.as_of,
        data_as_of=f.as_of,
        source_times={"binance": None, "okx": None},
        features=f.values,
        long_crowding=f.long_crowding,
        short_crowding=f.short_crowding,
        state=cast(Any, f.state),
        validated_states=(),
        input_ref="replay://" + digest,
        input_hash=digest,
    )
    rules = {}
    for name in RULES:
        rule = PositioningRiskConditionV1(scope_id=sample.scope_id, rule_id=name)  # type: ignore[arg-type]
        truth, value, reason = evaluate_positioning_condition(rule, sample, now=f.as_of)
        rules[name] = {"truth": truth, "value": value, "reason": reason}
    return {
        **values,
        "input_sha256": digest,
        "state": f.state,
        "crowding": {"long": f.long_crowding, "short": f.short_crowding},
        "feature_missing": list(f.missing),
        "sample_count": f.sample_count,
        "source_times": {"binance": None, "okx": None},
        "validated_states": [],
        "liquidations": None,
        "model_status": "unavailable",
        "model_reason": "current_model_not_known_at_historical_as_of",
        "reference_probabilities": None,
        "tail": dict.fromkeys(("up_3pct", "down_3pct", "up_5pct", "down_5pct")),
        "rules": rules,
        "suggestion": "不新增开仓；条件模型历史不可用、交易所采集时点未知，核对数据与现有止损。",
        "next_review": (f.as_of + timedelta(minutes=5)).isoformat(),
    }


def candidate_truth(
    rule: PositioningRiskConditionV1, row: dict[str, Any]
) -> tuple[str, str | None]:
    state = STATES.get(rule.rule_id)
    if state is None or row["state"] == "unknown":
        return "unknown", "unvalidated_candidate"
    if not rule.rule_id.startswith("crowding."):
        return ("true" if row["state"] == state else "false"), None
    value = row["crowding"]["long" if state == "A" else "short"]
    if value is None:
        return "unknown", "missing_feature"
    assert rule.threshold is not None
    if row["state"] == state and value >= rule.threshold:
        return "true", None
    if row["state"] == state and value > rule.threshold - rule.hysteresis:
        return "unknown", "positioning_hysteresis_hold"
    return "false", None


def alert_message(symbol: str, name: str, f: PositioningFeaturesV1) -> str:
    sample = PositioningRiskInputV1(
        scope_id="positioning:" + symbol,
        as_of=f.as_of,
        data_as_of=f.as_of,
        source_times={"binance": None, "okx": None},
        features=f.values,
        long_crowding=f.long_crowding,
        short_crowding=f.short_crowding,
        state=cast(Any, f.state),
        input_ref="replay://message",
        input_hash="0" * 64,
    )
    rule = PositioningRiskConditionV1(scope_id=sample.scope_id, rule_id=name)  # type: ignore[arg-type]
    return protection_message(rule, sample)


def outcome(bars: dict[datetime, tuple[float, ...]], at: datetime) -> dict[str, bool] | None:
    if at not in bars:
        return None
    path = [bars.get(at + timedelta(minutes=i)) for i in range(1, 241)]
    if any(row is None for row in path):
        return None
    valid = [row for row in path if row is not None]
    close = bars[at][3]
    return {
        "up": max(row[1] for row in valid) >= close * 1.03,
        "down": min(row[2] for row in valid) <= close * 0.97,
    }


def annotate(events: list[dict[str, Any]], minutes: dict[datetime, tuple[float, ...]]) -> None:
    for event in events:
        label = outcome(minutes, datetime.fromisoformat(event["as_of"]))
        if event["rule_id"] == "data.stale":
            event["false_positive"] = None
            event["outcome"] = "data_quality_alarm_not_price_prediction"
            continue
        name = event["rule_id"]
        hit = (
            (
                label["down"]
                if name == "crowding.long.high"
                else label["up"]
                if name in ("crowding.short.high", "deleverage.done")
                else any(label.values())
            )
            if label is not None
            else None
        )
        event["false_positive"] = not hit if hit is not None else None
        event["outcome"] = label
