"""Explain frozen qualification failures with their actual statistics; never decide gates."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any


def _number(value: object, *, percentage: bool = False) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return "缺失"
    return f"{value:.2%}" if percentage else f"{value:.6f}"


def _delta(title: str, evidence: Mapping[str, Any]) -> str:
    interval = evidence.get("ci95", [None, None])
    return (
        f"{title} ΔLL（条件−基准）={_number(evidence.get('difference'))}，"
        f"95%CI=[{_number(interval[0])}, {_number(interval[1])}]；"
        "要求 ΔLL<0 且区间上界<0。"
    )


def _monthly(evidence: Mapping[str, Any]) -> str:
    won, total = evidence.get("months_won"), evidence.get("months")
    fraction = (
        won / total if isinstance(won, int) and isinstance(total, int) and total > 0 else None
    )
    required = _number(evidence.get("month_win_fraction_required"), percentage=True)
    return f"月度改善 {won}/{total}={_number(fraction, percentage=True)}，要求≥{required}。"


def _calibration(evidence: Mapping[str, Any]) -> str:
    minimum = evidence.get("calibration_min_bin")
    bins = [
        row
        for row in evidence.get("reliability", [])
        if isinstance(minimum, int) and row.get("n", 0) >= minimum
    ]
    required = _number(evidence.get("calibration_max_gap"), percentage=True)
    if not bins:
        return f"可靠性分档（n≥{minimum}）无可用统计，要求偏差≤{required}。"
    worst = max(bins, key=lambda row: row["gap"])
    label = {"up": "上涨", "neutral": "震荡", "down": "下跌"}.get(worst["class"], worst["class"])
    gap = _number(worst["gap"], percentage=True)
    return (
        f"可靠性分档（n≥{minimum}）最大偏差{gap}（{label}档{worst['bin']}，"
        f"n={worst['n']}），要求≤{required}。"
    )


def validation_reasons(evidence: Mapping[str, Any]) -> list[str]:
    gates = evidence.get("gates", {})
    reasons = []
    if gates.get("1") is not True:
        reasons.append(_delta("总体", evidence.get("pooled", {})))
    if gates.get("2") is not True:
        for symbol, entry in evidence.get("by_symbol", {}).items():
            if entry.get("passes") is not True:
                reasons.append(_delta(symbol.removesuffix("USDT"), entry))
    if gates.get("3") is not True:
        reasons.append(_monthly(evidence))
    if gates.get("4") is not True:
        reasons.append(_calibration(evidence))
    if gates.get("5") is not True:
        holdout = evidence.get("holdout", {})
        reasons.append(
            f"最终留出 n={holdout.get('n', '缺失')}，"
            f"LL={_number(holdout.get('log_loss'))}，"
            f"基准LL={_number(holdout.get('base_log_loss'))}；要求样本数>0且LL≤基准。"
        )
    return reasons
