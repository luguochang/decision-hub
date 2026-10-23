"""研究交付条件的纯判定；实际产物检查由各生产阶段负责。"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from math import isfinite
from typing import Literal


@dataclass(frozen=True)
class QualificationInput:
    """由冻结信息集、预测、方案、审核和发布阶段提供的已核验事实。

    普通市场传入一个方向分布；事件研究传入 p 及每个条件 q 分布。
    事件 q 的顺序与预定义 event_scenarios 一致，p 的键须完整匹配情景。
    plan_complete 表示已检查费用、资金费、止损止盈、触发失效，
    以及观望结论转为可操作的条件；报告标志须来自实际持久化回读。
    """

    decision_at: datetime
    known_ats: tuple[datetime, ...]
    horizon: Literal["4h", "24h", "72h"]
    forecast_horizon: Literal["4h", "24h", "72h"]
    probability_distributions: tuple[Mapping[str, float], ...]
    key_evidence_count: int
    counter_evidence_count: int
    sources_traceable: bool
    plan_complete: bool
    independent_review_passed: bool
    report_persisted_and_readable: bool
    research_kind: Literal["ordinary", "event"] = "ordinary"
    event_scenarios: tuple[str, ...] = ()


def qualification_issues(value: QualificationInput) -> tuple[str, ...]:
    """返回全部不合格原因；空元组仅表示输入所代表的六条件通过。"""
    issues: list[str] = []
    if not _information_is_frozen(value):
        issues.append("信息集缺少数据时点，或时点未带时区、未严格早于决策时点")
    if not _probabilities_are_complete(value):
        issues.append(
            "概率分布须完整覆盖方向或事件情景、有限、在 0 到 1 内且和为 1，并匹配研究期限"
        )
    if (
        value.key_evidence_count < 3
        or value.counter_evidence_count < 1
        or not value.sources_traceable
    ):
        issues.append("关键证据须至少 3 条、反证至少 1 条，且证据来源可追溯")
    if not value.plan_complete:
        issues.append("方案未完整核验费用、资金费、止损止盈、触发失效及观望转操作条件")
    if not value.independent_review_passed:
        issues.append("研究未通过独立审核")
    if not value.report_persisted_and_readable:
        issues.append("报告未确认持久化且可读取")
    return tuple(issues)


def _information_is_frozen(value: QualificationInput) -> bool:
    if not value.known_ats or value.decision_at.utcoffset() is None:
        return False
    decision_at = value.decision_at.astimezone(UTC)
    return all(
        known_at.utcoffset() is not None and known_at.astimezone(UTC) < decision_at
        for known_at in value.known_ats
    )


def _probabilities_are_complete(value: QualificationInput) -> bool:
    return (
        value.horizon in ("4h", "24h", "72h")
        and value.forecast_horizon == value.horizon
        and bool(value.probability_distributions)
        and _coverage_is_complete(value)
        and all(_distribution_is_valid(item) for item in value.probability_distributions)
    )


def _coverage_is_complete(value: QualificationInput) -> bool:
    directions = {"up", "down", "neutral"}
    distributions = value.probability_distributions
    if value.research_kind == "ordinary":
        return (
            not value.event_scenarios
            and len(distributions) == 1
            and set(distributions[0]) == directions
        )
    if value.research_kind != "event":
        return False
    scenarios = value.event_scenarios
    return (
        bool(scenarios)
        and all(name.strip() for name in scenarios)
        and len(set(scenarios)) == len(scenarios)
        and len(distributions) == len(scenarios) + 1
        and set(distributions[0]) == set(scenarios)
        and all(set(distribution) == directions for distribution in distributions[1:])
    )


def _distribution_is_valid(distribution: Mapping[str, float]) -> bool:
    probabilities = tuple(distribution.values())
    if not probabilities or not all(
        not isinstance(probability, bool) and isfinite(probability) and 0.0 <= probability <= 1.0
        for probability in probabilities
    ):
        return False
    # 十进制容差边界不得被二进制舍入误差或外部 Decimal context 改变。
    total = sum((Fraction(str(probability)) for probability in probabilities), start=Fraction(0))
    return abs(total - 1) <= Fraction(1, 1_000_000)
