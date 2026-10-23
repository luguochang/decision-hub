"""只显示已核验的v4激活契约；旧版本输出保持空字符串。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from packages.core_v3.reporting.html_sections import text
from packages.core_v3.reporting.offline_report import OfflineReport

if TYPE_CHECKING:
    from packages.core_v3.forecast.plan_activation_models import (
        ActivationRequirement,
        SideActivation,
    )


def _requirements(items: tuple[ActivationRequirement, ...]) -> str:
    return (
        "<ul>"
        + "".join(
            f'<li><span class="tag warning">未核验</span> {text(item.description)}</li>'
            for item in items
        )
        + "</ul>"
    )


def _side(side: SideActivation) -> str:
    direction = "做多" if side.side == "long" else "做空"
    status = {
        "selected": "研究候选",
        "not_selected": "未选方向",
        "watch": "观望",
    }[side.candidate_status]
    return (
        f'<article class="card"><h3>{direction} · {status} · 未激活</h3>'
        "<details><summary>继续观望</summary>"
        f"{_requirements(side.continue_watch)}</details>"
        "<details><summary>解除与执行前置条件</summary>"
        f"{_requirements(side.release_requirements)}</details></article>"
    )


def activation(value: OfflineReport) -> str:
    if value.plan.schema_version != 4:
        return ""
    contract = value.plan.activation
    if contract is None:
        raise ValueError("v4报告缺少已核验的激活契约。")
    unknowns = "".join(
        f"<li><b>{'执行阻断' if item.effect == 'execution_blocker' else '研究限制'}</b> · "
        f"{text(item.requirement)}</li>"
        for item in contract.unknown_factors
    )
    return (
        '<section class="note"><h2>两侧激活前置条件</h2>'
        "<p>两侧当前均未激活。价格进入区间、研究方向选择及审核通过均不签发下单许可。</p>"
        f"<p>{text(contract.selection_audit.interpretation)}</p>"
        f'<div class="grid">{"".join(_side(side) for side in contract.sides)}</div>'
        f"<h3>未知因素与处置</h3><ul>{unknowns}</ul>"
        f"<h3>实际入场重核</h3>{_requirements(contract.recheck_requirements)}</section>"
    )
