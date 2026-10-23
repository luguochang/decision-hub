"""事前固定的1x完整bar纸政策；触发、候选和实际落账必须分开。"""

from datetime import datetime, timedelta
from typing import Literal, Self

from pydantic import Field, model_validator

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.plan_cost_models import PaperCostPolicy
from packages.core_v3.paper.execution_models import (
    BarDecision,
    ExecutionModel,
    OcoResolution,
    PaperBar,
    PaperOrderTerms,
)
from packages.core_v3.paper.models import digest, number, utc


class PaperExecutionPolicy(ExecutionModel):
    schema_version: Literal[1] = 1
    policy_id: str = Field(min_length=1)
    configured_at: datetime
    fee_policy: PaperCostPolicy
    leverage: Literal["1"] = "1"
    quantity_policy: Literal["explicit_contracts_no_resize"] = "explicit_contracts_no_resize"
    liquidity_model: Literal["unmeasured_full_remaining_size"] = "unmeasured_full_remaining_size"
    bar_policy: Literal["first_complete_minute"] = "first_complete_minute"
    trigger_policy: Literal["receipt_then_next_complete_bar"] = "receipt_then_next_complete_bar"
    oco_policy: Literal["stop_first_unordered_ohlc"] = "stop_first_unordered_ohlc"
    label: Literal["完整bar纸政策，非交易所成交"] = "完整bar纸政策，非交易所成交"

    @model_validator(mode="after")
    def prior_fee_policy(self) -> Self:
        policy = PaperCostPolicy.model_validate(self.fee_policy.model_dump(mode="python"))
        if policy.configured_at > self.configured_at:
            raise ValueError("执行政策不能提前使用尚未配置的费用政策。")
        return self

    @property
    def sha256(self) -> str:
        return digest(self.model_dump(mode="json"))


def validate_policy(policy: PaperExecutionPolicy, *, confirmed_at: datetime, leverage: str) -> None:
    checked = PaperExecutionPolicy.model_validate(
        policy.model_dump(mode="python", warnings="error")
    )
    if checked.configured_at > utc(confirmed_at) or number(leverage) != 1:
        raise ValueError("正式首版仅接受事前已知政策、用户显式1x数量，不自动提高杠杆。")


def _decision(
    terms: PaperOrderTerms,
    bar: PaperBar,
    policy: PaperExecutionPolicy,
    action: Literal["wait", "trigger", "fill"],
    reason: str,
    price: str | None = None,
) -> BarDecision:
    return BarDecision(
        action=action,
        price=price,
        quantity_contracts=terms.quantity_contracts,
        effective_at=bar.close_at if action == "fill" else None,
        triggered_at=bar.known_at if action == "trigger" else None,
        reason=reason,
        bar_observation_id=bar.artifact_observation_id,
        policy_sha256=policy.sha256,
    )


def _first_open(terms: PaperOrderTerms) -> datetime:
    activation = max(terms.activation_at, terms.triggered_at or terms.activation_at)
    floor = activation.replace(second=0, microsecond=0)
    first = floor if floor == activation else floor + timedelta(minutes=1)
    if terms.cursor_close_at is not None:
        if terms.cursor_close_at < first + timedelta(minutes=1):
            raise ValueError("执行游标必须来自此前完整观察的bar。")
        first = terms.cursor_close_at
    return first


def evaluate_bar(
    terms: PaperOrderTerms,
    bar: PaperBar,
    policy: PaperExecutionPolicy,
    *,
    as_of: datetime,
) -> BarDecision:
    terms = PaperOrderTerms.model_validate(terms.model_dump(mode="python", warnings="error"))
    bar = PaperBar.model_validate(bar.model_dump(mode="python", warnings="error"))
    policy = PaperExecutionPolicy.model_validate(policy.model_dump(mode="python", warnings="error"))
    now = utc(as_of)
    validate_policy(policy, confirmed_at=terms.activation_at, leverage="1")
    if terms.symbol != bar.symbol or bar.known_at > now:
        raise CoreError(
            ErrorCode.FEATURE_NOT_FOUND,
            "未找到对应且当时已知的完整bar。",
            reason="paper_bar_unknown",
        )
    if now >= terms.expires_at or bar.close_at >= terms.expires_at:
        return _decision(terms, bar, policy, "wait", "expired_cancel_required")
    expected = _first_open(terms)
    if terms.cursor_close_at is not None and terms.cursor_close_at > now:
        raise ValueError("执行游标不能来自未来。")
    if bar.open_at < expected:
        return _decision(terms, bar, policy, "wait", "before_activation_or_already_observed")
    if bar.open_at > expected:
        raise CoreError(
            ErrorCode.FEATURE_NOT_FOUND,
            "缺少首个未处理bar，不能跳向有利行情。",
            reason="paper_bar_gap",
        )
    if terms.kind in {"stop_market", "take_profit_market"} and terms.triggered_at is None:
        if terms.trigger_price is None:
            raise ValueError("触发阈值不能缺失，不能补零。")
        threshold = number(terms.trigger_price)
        hit = (
            number(bar.raw[2]) >= threshold
            if terms.trigger_operator == "ge"
            else number(bar.raw[3]) <= threshold
        )
        return _decision(
            terms,
            bar,
            policy,
            "trigger" if hit else "wait",
            "threshold_observed" if hit else "threshold_not_observed",
        )
    if terms.kind != "limit":
        return _decision(terms, bar, policy, "fill", "first_complete_bar_close", bar.raw[4])
    return _limit(terms, bar, policy)


def _limit(terms: PaperOrderTerms, bar: PaperBar, policy: PaperExecutionPolicy) -> BarDecision:
    if terms.limit_price is None:
        raise ValueError("限价必须明确。")
    limit, opened = number(terms.limit_price), number(bar.raw[1])
    marketable = opened <= limit if terms.action == "buy" else opened >= limit
    if marketable:
        return _decision(terms, bar, policy, "fill", "resting_limit_at_open", bar.raw[1])
    if number(bar.raw[3]) <= limit <= number(bar.raw[2]):
        return _decision(terms, bar, policy, "fill", "resting_limit_touched", terms.limit_price)
    return _decision(terms, bar, policy, "wait", "resting_limit_not_touched")


def protective_candidates(
    *,
    side: str,
    stop_price: str,
    take_profit_price: str,
    bar: PaperBar,
) -> OcoResolution:
    checked = PaperBar.model_validate(bar.model_dump(mode="python", warnings="error"))
    stop, target = number(stop_price), number(take_profit_price)
    if (
        side not in {"long", "short"}
        or min(stop, target) <= 0
        or (stop >= target if side == "long" else stop <= target)
    ):
        raise ValueError("保护阈值方向必须明确且几何有效。")
    high, low = number(checked.raw[2]), number(checked.raw[3])
    stop_hit = low <= stop if side == "long" else high >= stop
    target_hit = high >= target if side == "long" else low <= target
    return OcoResolution(
        choice="stop" if stop_hit else "take_profit" if target_hit else None,
        ambiguous=stop_hit and target_hit,
    )
