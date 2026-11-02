"""Full live facts can notify; research qualification never transfers to action advice."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from ..ports.positioning_risk_v2 import PositioningRiskConditionV2, PositioningRiskInputV2

RISK_BASIS_FIELDS = (
    "scope_id",
    "data_as_of",
    "source_times",
    "features",
    "long_crowding",
    "short_crowding",
    "state",
    "state_conditions",
    "liquidation_complete",
    "liquidation_reference_hours",
    "liquidation_long_1h",
    "liquidation_short_1h",
    "liquidation_percentile99",
    "liquidation_reference",
)


def risk_basis(sample: PositioningRiskInputV2) -> dict[str, Any]:
    fields = sample.model_dump()
    result = {key: fields[key] for key in RISK_BASIS_FIELDS}
    result["data_as_of"] = sample.data_as_of.isoformat() if sample.data_as_of else None
    result["source_times"] = {
        name: at.isoformat() if at else None for name, at in sample.source_times.items()
    }
    return result


def _bound(sample: PositioningRiskInputV2) -> bool:
    try:
        raw = Path(sample.input_ref).read_bytes()
        if hashlib.sha256(raw).hexdigest() != sample.input_hash:
            return False
        body = json.loads(raw)
        return isinstance(body, dict) and body.get("risk_basis") == risk_basis(sample)
    except (OSError, ValueError, TypeError):
        return False


def _state_condition(
    rule: PositioningRiskConditionV2,
    sample: PositioningRiskInputV2,
) -> tuple[str, float | None, str | None]:
    states: dict[str, Literal["A", "B", "C", "D"]] = {
        "crowding.long.high": "A",
        "crowding.short.high": "B",
        "deleverage.done": "C",
        "vol.compression": "D",
    }
    expected = states[rule.rule_id]
    condition = sample.state_conditions.get(expected, "unknown")
    if rule.rule_id.startswith("crowding."):
        value = sample.long_crowding if expected == "A" else sample.short_crowding
        if value is None or condition == "unknown":
            return "unknown", None, "positioning_features_missing"
        assert rule.threshold is not None
        if condition == "true" and value >= rule.threshold and sample.state == expected:
            return "true", value, None
        funding = sample.features.get("funding")
        sign = isinstance(funding, float) and (funding > 0 if expected == "A" else funding < 0)
        if rule.threshold - rule.hysteresis < value < rule.threshold and (
            sample.state == expected or sign
        ):
            return "unknown", value, "positioning_hysteresis_hold"
        return "false", value, None
    if condition == "unknown":
        return "unknown", None, "positioning_features_missing"
    matched = condition == "true" and sample.state == expected
    return ("true" if matched else "false"), float(matched), None


def evaluate_full_condition(
    rule: PositioningRiskConditionV2,
    sample: PositioningRiskInputV2,
    *,
    now: datetime,
) -> tuple[str, float | None, str | None]:
    if rule.scope_id != sample.scope_id:
        return "error", None, "positioning_input_basis_mismatch"
    if any(
        at is not None and at > now
        for at in (sample.as_of, sample.data_as_of, *sample.source_times.values())
    ):
        return "error", None, "positioning_input_future_time"
    if not _bound(sample):
        return "error", None, "positioning_full_input_binding_mismatch"
    stale = False
    for venue in ("binance", "okx"):
        at = sample.source_times.get(venue)
        stale |= at is None or (now - at).total_seconds() > rule.expires_after_seconds
    if rule.rule_id == "data.stale":
        return ("true" if stale else "false"), float(stale), None
    if stale or sample.data_as_of is None:
        return "unknown", None, "positioning_sources_stale"
    if (now - sample.data_as_of).total_seconds() > rule.expires_after_seconds:
        return "unknown", None, "positioning_features_stale"
    if rule.rule_id == "liquidation.spike":
        values = (sample.liquidation_long_1h, sample.liquidation_short_1h)
        reference = sample.liquidation_reference
        if (
            not sample.liquidation_complete
            or sample.liquidation_reference_hours < 168
            or sample.liquidation_percentile99 is None
            or None in values
            or reference.get("status") != "ready"
            or reference.get("symbol") != sample.scope_id.removeprefix("positioning:")
            or reference.get("reference_hours") != sample.liquidation_reference_hours
            or any(
                not isinstance(reference.get(name), str) or len(reference[name]) != 64
                for name in ("state_sha256", "observation_sha256", "reference_sha256")
            )
        ):
            return "unknown", None, "positioning_liquidation_coverage_insufficient"
        value = max(value for value in values if value is not None)
        return ("true" if value >= sample.liquidation_percentile99 else "false"), value, None
    return _state_condition(rule, sample)


def observation_alert(
    rule: PositioningRiskConditionV2,
    sample: PositioningRiskInputV2,
) -> dict[str, Any]:
    labels = {
        "crowding.long.high": "多头拥挤分位已满足候选阈值及连续确认条件。",
        "crowding.short.high": "空头拥挤分位已满足候选阈值及连续确认条件。",
        "deleverage.done": "24h持仓下降、同期清算放大和双源资金费转负的观测条件已满足。",
        "vol.compression": "波动压缩和持仓集中观测条件已满足。",
        "liquidation.spike": "完整1h单边清算金额达到其过去30天小时参考的99分位。",
        "data.stale": "主要交易所数据已过期或缺失，当前风险未知。",
    }
    body = labels[rule.rule_id] + (
        f"多头分位={sample.long_crowding}，空头分位={sample.short_crowding}，"
        f"资金费z={sample.features.get('f3')}。这是风险事实提醒，方向与操作优势未知。"
    )
    return dict(
        schema_version="positioning-risk-alert.v2",
        alarm_kind="positioning_observation",
        observation=dict(
            rule_id=rule.rule_id,
            truth="true",
            facts=risk_basis(sample),
            feature_semantics=sample.feature_semantics,
            input_ref=sample.input_ref,
            input_sha256=sample.input_hash,
        ),
        observation_message=body,
        message=body,
        protection=dict(
            status="not_qualified",
            message=None,
            qualification_ref=None,
            reason="positioning_full_state_protection_not_qualified",
        ),
        prediction_hit=False,
        financial_qualified=False,
        execution_authorized=False,
    )
