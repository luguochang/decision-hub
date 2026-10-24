"""确认的报告、政策与行情均从本地真实原件反查，不能由DTO自证。"""

from collections.abc import Sequence
from datetime import datetime

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.paper.execution_policy import validate_policy
from packages.core_v3.paper.instrument import (
    base_quantity,
    validate_price,
    verify_instrument_observation,
)
from packages.core_v3.paper.models import canonical_bytes, digest
from packages.core_v3.paper.order_models import ConfirmPaperOrder, FrozenOrder
from packages.core_v3.paper.order_sources import verify_bar, verify_policy
from packages.core_v3.paper.position import PaperPosition, PositionMark
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.artifacts import ArtifactStore


def reject(reason: str) -> CoreError:
    return CoreError(
        ErrorCode.STAGE_TRANSITION_INVALID, "PAPER 订单确认或当前状态不合法。", reason=reason
    )


def published_plan(reports: ReportStore, command: ConfirmPaperOrder, now: datetime) -> PlanBundle:
    stored = reports.get_published(command.report_id)
    if stored is None:
        raise reject("paper_report_not_published")
    plan = PlanBundle.model_validate_json(
        canonical_bytes(stored.snapshot.body.run.checkpoint["plan"])
    )
    if (
        digest(plan.model_dump(mode="json")) != command.plan_sha256
        or stored.record.created_at > now
        or plan.as_of > now
        or plan.selected_side != command.side
        or (not command.reduce_only and now >= plan.target_end)
        or not (plan.long if command.side == "long" else plan.short).geometry_valid
    ):
        raise reject("paper_plan_identity_side_or_time")
    return plan


def freeze_order(
    artifacts: ArtifactStore, reports: ReportStore, command: ConfirmPaperOrder, now: datetime
) -> FrozenOrder:
    plan = published_plan(reports, command, now)
    instrument = verify_instrument_observation(
        artifacts, observation_id=command.instrument_observation_id, symbol=plan.symbol, as_of=now
    )
    policy = verify_policy(artifacts, command.policy_observation_id, as_of=now)
    validate_policy(policy, confirmed_at=now, leverage=command.leverage)
    base_quantity(instrument.instrument, command.requested_contracts)
    for price in (command.limit_price, command.trigger_price):
        if price is not None:
            validate_price(instrument.instrument, price)
    reference = verify_bar(
        artifacts, command.reference_observation_id, symbol=plan.symbol, as_of=now
    )
    if command.expires_at <= now or (
        not command.reduce_only and command.expires_at > plan.target_end
    ):
        raise reject("paper_order_expiry_invalid")
    return FrozenOrder(
        command=command,
        confirmed_at=now,
        instrument=instrument,
        policy=policy,
        reference=reference,
        position_id=command.position_id or "position-" + digest(command.order_id),
    )


def verified_marks(
    artifacts: ArtifactStore,
    positions: Sequence[PaperPosition],
    observation_ids: dict[str, str],
    now: datetime,
) -> dict[str, PositionMark]:
    result: dict[str, PositionMark] = {}
    for position in positions:
        observation = observation_ids.get(position.position_id)
        if observation is None:
            raise CoreError(
                ErrorCode.FEATURE_NOT_FOUND,
                "持仓缺少实际估值原件。",
                reason="position_mark_missing",
            )
        bar = verify_bar(artifacts, observation, symbol=position.symbol, as_of=now)
        result[position.position_id] = PositionMark(
            symbol=position.symbol,
            quantity_currency=position.quantity_currency,
            price=bar.raw[4],
            price_unit="USDT_per_base_asset",
            event_time=bar.close_at,
            known_at=bar.known_at,
            source_id=bar.source_id,
            artifact_observation_id=bar.artifact_observation_id,
        )
    return result
