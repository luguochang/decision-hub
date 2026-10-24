"""固定 Decimal50 的纯数值比较；不使用缺失调查分布估算显著性。"""

from datetime import datetime
from decimal import Decimal, DecimalException, Inexact, Rounded, localcontext
from typing import Literal, cast

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.consensus_models import utc
from packages.core_v3.forecast.event_scenario_models import (
    Comparison,
    MetricInput,
    MetricSurprise,
    PublicationWindow,
)
from packages.core_v3.forecast.event_scenario_rules import vector


def invalid(reason: str) -> CoreError:
    return CoreError(ErrorCode.EVIDENCE_INSUFFICIENT, "事件数值关系不可判定。", reason=reason)


def _reason(item: MetricInput) -> str | None:
    if item.source_conflict:
        return "source_conflict"
    if item.identity.family == "FOMC" and item.identity.phase in {"statement", "press_conference"}:
        return "qualitative_only"
    if not item.identity.proven or (item.actual_identity and not item.actual_identity.proven):
        return "identity_unproven"
    if item.actual_identity is not None and item.identity != item.actual_identity:
        return "identity_mismatch"
    if item.actual is None or item.actual_identity is None or item.actual_observation_id is None:
        return "missing_actual"
    if item.consensus is None or item.consensus_observation_id is None:
        return "missing_consensus"
    return None


def _compare(item: MetricInput) -> MetricSurprise:
    unit = item.identity.unit
    reason = _reason(item)
    difference, relation = None, None
    if reason is None:
        with localcontext() as context:
            context.prec = 50
            context.traps[Inexact] = True
            context.traps[Rounded] = True
            multiplier = Decimal({"K": "1000", "M": "1000000", "B": "1000000000"}.get(unit, "1"))
            delta = (
                Decimal(cast(str, item.actual)) - Decimal(cast(str, item.consensus))
            ) * multiplier
            difference = (
                format(delta, "f").rstrip("0").rstrip(".") if delta % 1 else str(int(delta))
            )
            relation = (
                "above_consensus"
                if delta > 0
                else "below_consensus"
                if delta < 0
                else "in_line_numeric"
            )
    return MetricSurprise(
        metric_id=item.identity.metric_id,
        actual_observation_id=item.actual_observation_id,
        consensus_observation_id=item.consensus_observation_id,
        actual=item.actual,
        consensus=item.consensus,
        difference=difference,
        difference_unit="percentage_points"
        if unit == "%"
        else "basis_points"
        if unit == "bps"
        else "base_quantity",
        relation=relation,
        reason=reason,
    )


def compare_metrics(inputs: tuple[MetricInput, ...]) -> Comparison:
    try:
        checked = tuple(
            MetricInput.model_validate(i.model_dump(mode="python", warnings="error"))
            for i in inputs
        )
        if not checked or len({i.identity.metric_id for i in checked}) != len(checked):
            raise ValueError("必需指标为空或重复。")
        metrics = tuple(_compare(item) for item in checked)
        covered = sum(item.relation is not None for item in metrics)
        reasons = {item.reason for item in metrics}
        status = (
            "source_conflict"
            if "source_conflict" in reasons
            else "qualitative_only"
            if reasons == {"qualitative_only"}
            else "complete"
            if covered == len(metrics)
            else "partial"
            if covered
            else "unavailable"
        )
        return Comparison(
            metrics=metrics,
            required=len(metrics),
            covered=covered,
            status=status,
            vector=cast(
                Literal["all_above", "all_below", "all_inline", "mixed"] | None, vector(metrics)
            ),
        )
    except (ValueError, TypeError, DecimalException, OverflowError):
        raise invalid("numeric_input_invalid") from None


def publication_latency(window: PublicationWindow, persisted_at: datetime) -> tuple[str, str, bool]:
    """仅计算调用者给出的时钟区间；本函数不验证来源，不能单独作为验收证明。"""
    try:
        checked = PublicationWindow.model_validate(
            window.model_dump(mode="python", warnings="error")
        )
        observed = utc(persisted_at)
        if observed < checked.latest:
            raise ValueError("公报耐久观察时点早于公布时点。")
        with localcontext() as context:
            context.prec = 50
            durations: list[Decimal] = []
            for origin in (checked.latest, checked.earliest):
                delta = observed - origin
                microseconds = (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds
                durations.append(Decimal(microseconds) / Decimal(1000000))
            lower, upper = durations
            return format(lower, "f"), format(upper, "f"), upper <= 300
    except (ValueError, TypeError, DecimalException, OverflowError):
        raise invalid("publication_clock_invalid") from None
