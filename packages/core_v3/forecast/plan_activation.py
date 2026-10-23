"""从同一冻结方案推导激活前置清单，不能把价格触发或研究选择当成执行。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from packages.core_v3.forecast.aggregation_models import ForecastAggregate
from packages.core_v3.forecast.base_rate_models import Direction
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.plan_activation_models import (
    ActivationRequirement,
    ActivationSide,
    ActivationSources,
    ActivationUnknown,
    CandidateSelection,
    PlanActivation,
    RequirementId,
    SelectionAudit,
    SideActivation,
)
from packages.core_v3.forecast.plan_cost_models import PlanCostInputs

if TYPE_CHECKING:
    from packages.core_v3.forecast.plan_models import SidePlan

REQUIREMENTS: dict[RequirementId, str] = {
    "no_execution_authorization": (
        "本报告仅记录未激活研究候选，无下单许可；价格进入触发区间不解除观望。"
    ),
    "research_validity": "研究到期、来源变化或关键反证未处置时继续观望，不用晚到资料回填旧报告。",
    "independent_review": "独审问题须逐项处置并通过独立审核；审核批准本身仍不是成交或执行授权。",
    "execution_verification": "实际执行原件、合约参数、数量、保证金和成本未另行核验前继续观望。",
    "unknown_risk_disposition": (
        "未知事件、专业证据与周末影响须记录为接受的研究限制或阻止执行的风险；"
        "不得冒充无事件、无风险。"
    ),
    "research_revalidation": (
        "若需更新方向、证据、期限或失效依据，先发起新冻结研究并重新审核，不改写旧方案。"
    ),
    "explicit_paper_confirmation": (
        "取得独立执行时点核验记录与用户显式PAPER确认，未选择方向不得因碰价自行激活。"
    ),
    "instrument_parameters": (
        "以执行时点真实原件核验合约单位、tick、lot和最小数量；理论价格不是可下单报价。"
    ),
    "actual_entry_price_time": (
        "实际入场价和入场时钟须由新原件确定，偏离固定参考假设时重新计算风险与成本。"
    ),
    "actual_exit_clock": (
        "明确实际退出时钟或持有假设、到期与提前退出规则；持有期变化须重算结算次数。"
    ),
    "quantity_margin_parameters": (
        "显式确认数量、单位、保证金、可用权益和风险限额，不把每1 USDT情景当成实际仓位。"
    ),
    "actual_fees": (
        "核验实际适用费率或显式PAPER费用政策，按实际价格和数量重算费用；"
        "非账户实测费率不得冒称实测。"
    ),
    "actual_funding": (
        "按实际入退出时钟重数资金费结算，逐次真实结算来源用于实际成本；冻结费率投影不是实际结算。"
    ),
    "execution_costs": (
        "价差、滑点和深度须另取执行证据或显式PAPER假设；未测值不得填零，也不得声称真实净收益。"
    ),
    "candidate_selection": (
        "仅本次选定方向可继续核验，多空互斥；换方向或watch解除需新研究与复核，"
        "不由碰价自动改变选择。"
    ),
}

CONTINUE_WATCH: tuple[RequirementId, ...] = (
    "no_execution_authorization",
    "research_validity",
    "independent_review",
    "execution_verification",
    "unknown_risk_disposition",
)
RELEASE: tuple[RequirementId, ...] = (
    "research_revalidation",
    "independent_review",
    "candidate_selection",
    "explicit_paper_confirmation",
    "instrument_parameters",
    "actual_entry_price_time",
    "actual_exit_clock",
    "quantity_margin_parameters",
    "actual_fees",
    "actual_funding",
    "execution_costs",
)
RECHECK: tuple[RequirementId, ...] = (
    "actual_entry_price_time",
    "actual_exit_clock",
    "quantity_margin_parameters",
    "actual_fees",
    "actual_funding",
    "execution_costs",
)


def _requirements(keys: tuple[RequirementId, ...]) -> tuple[ActivationRequirement, ...]:
    return tuple(ActivationRequirement(id=key, description=REQUIREMENTS[key]) for key in keys)


def _unknowns() -> tuple[ActivationUnknown, ...]:
    return (
        ActivationUnknown(
            factor="calendar",
            knowledge="not_connected",
            effect="research_limitation",
            requirement="事件日历未接入；审核须明确接受这一研究限制或继续观望，需要新资料时发起新研究。",
        ),
        ActivationUnknown(
            factor="event_overlap",
            knowledge="unknown",
            effect="research_limitation",
            requirement="事件是否重叠未知，不能当无事件；执行前须说明接受限制还是阻止执行。",
        ),
        ActivationUnknown(
            factor="professional_evidence",
            knowledge="not_verified",
            effect="research_limitation",
            requirement="角色名称和共同证据不证明独立宏观、资金信息；审核须评价缺口，不能用低分歧冒充交叉确认。",
        ),
        ActivationUnknown(
            factor="liquidity",
            knowledge="not_measured",
            effect="execution_blocker",
            requirement="流动性、价差、滑点和深度未测量，须另行执行核验或显式PAPER政策，不得以零值放行。",
        ),
        ActivationUnknown(
            factor="weekend_impact",
            knowledge="unknown",
            effect="research_limitation",
            requirement="UTC周末交集是可计算时钟事实，方向和流动性影响仍未知，不赋予确定影响。",
        ),
    )


def _audit(forecast: ForecastAggregate, chosen: SidePlan | None, valid: bool) -> SelectionAudit:
    probabilities = forecast.probabilities
    directions: tuple[Direction, ...] = ("up", "down", "neutral")
    leaders: list[Direction] = []
    for key in directions:
        if probabilities[key] == max(probabilities.values()):
            leaders.append(key)
    shared = set(forecast.views[0].evidence_source_ids)
    for view in forecast.views[1:]:
        shared.intersection_update(view.evidence_source_ids)
    return SelectionAudit(
        directional_leaders=tuple(leaders),
        probabilities=dict(probabilities),
        geometry_valid=valid,
        target_net_return=None
        if chosen is None or chosen.target_scenario is None
        else chosen.target_scenario.net_return,
        shared_evidence_source_ids=tuple(sorted(shared)),
        interpretation="唯一方向领先、有效几何及正目标净情景只解释研究候选选择，不证明正期望收益、可交易优势或执行许可。"
        "三角色不等于三份独立信息，低分歧不证明概率可靠；经验频率与主观概率未校准，历史PIT为false，不是历史预测成绩。",
    )


def _side(side: ActivationSide, selected: CandidateSelection) -> SideActivation:
    status = "watch" if selected == "watch" else "selected" if selected == side else "not_selected"
    return SideActivation(
        side=side,
        candidate_status=status,
        continue_watch=_requirements(CONTINUE_WATCH),
        release_requirements=_requirements(RELEASE),
    )


def build_activation(
    forecast: ForecastAggregate,
    costs: PlanCostInputs,
    long: SidePlan,
    short: SidePlan,
    selected: CandidateSelection,
) -> PlanActivation:
    evidence_sha = forecast.input_manifest.get("evidence_sha256")
    if not isinstance(evidence_sha, str):
        raise ValueError("激活契约必须绑定冻结证据指纹。")
    chosen = long if selected == "long" else short if selected == "short" else None
    return PlanActivation(
        selected_candidate=selected,
        source_binding=ActivationSources(
            inputs_sha256=forecast.inputs_sha256,
            forecast_sha256=digest(forecast.model_dump(mode="json")),
            costs_sha256=costs.manifest_sha256,
            evidence_sha256=evidence_sha,
        ),
        selection_audit=_audit(forecast, chosen, long.geometry_valid and short.geometry_valid),
        sides=(_side("long", selected), _side("short", selected)),
        unknown_factors=_unknowns(),
        recheck_requirements=_requirements(RECHECK),
    )
