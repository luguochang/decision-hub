"""仅修订候选方案的放行语义，旧契约与理论价格计算保持可重放。"""

from typing import Literal

from packages.core_v3.horizons import Horizon

type PlanVersion = Literal[1, 2, 3, 4]

REVIEWED_RELEASE = (
    "进行新冻结研究并核验全部来源与关键证据，晚到数据不得回填旧研究",
    "重新计算有效止损止盈几何，确保所选侧在PAPER政策下目标净情景为正；此条件不代表正期望收益",
    "解决本次审核问题后重新通过独立审核，方向唯一占优不代表正期望收益",
    "复核PAPER成本政策及实际入场成本、价差、滑点、深度和执行参数；缺项继续观望",
    "仅所选方向可作为候选且多空互斥，实际入场价格变化须重新计算风险与成本",
)


def plan_requires_audit(version: PlanVersion) -> bool:
    return version >= 2


def plan_geometry_label(horizon: Horizon) -> str:
    return f"{horizon}绝对终点收益价距工程规则，非首次触达分位"


def plan_labels(version: PlanVersion) -> tuple[str, str]:
    if version == 1:
        return (
            "理论未按tick/lot取整，非可下单报价",
            "假设as_of按参考价入场并持有至target_end，非预计触达时刻",
        )
    return (
        "理论PAPER候选，未按tick/lot取整；滑点、价差和深度未纳入成本；"
        "观望时多空均不激活，仅所选方向可作为互斥候选，执行前须核验实际参数与成本",
        "仅假设研究时点按固定参考价入场并持有至目标截止，非预计触达时刻；"
        "净情景不适用于整个触发区间，实际入场价变化须重新计算风险与成本",
    )
