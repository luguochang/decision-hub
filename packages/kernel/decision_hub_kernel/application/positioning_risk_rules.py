"""Pure positioning rules; statistical eligibility is distinct from stale data."""

from __future__ import annotations

from datetime import datetime

from ..ports.positioning_risk import PositioningRiskConditionV1, PositioningRiskInputV1


def _stale(rule: PositioningRiskConditionV1, sample: PositioningRiskInputV1, now: datetime) -> bool:
    for venue in ("binance", "okx"):
        at = sample.source_times.get(venue)
        if at is None or (now - at).total_seconds() > rule.expires_after_seconds:
            return True
    return False


def evaluate_positioning_condition(
    rule: PositioningRiskConditionV1,
    sample: PositioningRiskInputV1,
    *,
    now: datetime,
) -> tuple[str, float | None, str | None]:
    if sample.scope_id != rule.scope_id:
        return "error", None, "positioning_input_basis_mismatch"
    times = [sample.as_of, sample.data_as_of, *sample.source_times.values()]
    if any(t is not None and t > now for t in times):
        return "error", None, "positioning_input_future_time"
    stale = _stale(rule, sample, now)
    if rule.rule_id == "data.stale":
        return ("true" if stale else "false"), float(stale), None
    if stale or sample.data_as_of is None:
        return "unknown", None, "positioning_sources_stale"
    if (now - sample.data_as_of).total_seconds() > rule.expires_after_seconds:
        return "unknown", None, "positioning_features_stale"
    if rule.rule_id == "liquidation.spike":
        values = (sample.liquidation_long_1h, sample.liquidation_short_1h)
        if (
            sample.liquidation_reference_hours < 168
            or not sample.liquidation_complete
            or sample.liquidation_percentile99 is None
            or None in values
        ):
            return "unknown", None, "positioning_liquidation_coverage_insufficient"
        value = max(v for v in values if v is not None)
        return ("true" if value >= sample.liquidation_percentile99 else "false"), value, None
    expected = {
        "crowding.long.high": "A",
        "crowding.short.high": "B",
        "deleverage.done": "C",
        "vol.compression": "D",
    }[rule.rule_id]
    if expected not in sample.validated_states:
        return "unknown", None, "positioning_state_not_validated"
    if rule.rule_id.startswith("crowding."):
        value = sample.long_crowding if expected == "A" else sample.short_crowding
        if value is None or sample.state == "unknown":
            return "unknown", None, "positioning_features_missing"
        assert rule.threshold is not None
        if value >= rule.threshold and sample.state == expected:
            return "true", value, None
        if value > rule.threshold - rule.hysteresis and sample.state == expected:
            return "unknown", value, "positioning_hysteresis_hold"
        return "false", value, None
    if sample.state == "unknown":
        return "unknown", None, "positioning_features_missing"
    return ("true" if sample.state == expected else "false"), float(sample.state == expected), None


def protection_message(rule: PositioningRiskConditionV1, sample: PositioningRiskInputV1) -> str:
    messages = {
        "crowding.long.high": "多头拥挤：持多者应降杠杆并核对止损，空仓者避免追多。",
        "crowding.short.high": "空头拥挤：持空者应降杠杆并核对止损，空仓者避免追空。",
        "deleverage.done": "去杠杆状态已满足验证规则：核对已有空仓的退出条件，勿直接反手。",
        "vol.compression": "波动压缩且持仓集中：方向未知，多空两侧均应降杠杆。",
        "liquidation.spike": "爆仓金额放大：核对止损和杠杆，当前变化不是开仓胜率。",
        "data.stale": "主要交易所数据已过期或缺失，当前风险未知，请核对数据采集。",
    }
    detail = (
        f"多头拥挤分位={sample.long_crowding}，空头拥挤分位={sample.short_crowding}；"
        f"资金费z={sample.features.get('f3')}，账户比分位={sample.features.get('f4')}，"
        f"OI变化分位={sample.features.get('f1_24h_percentile')}。"
    )
    return messages[rule.rule_id] + detail
