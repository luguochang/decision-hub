"""事务内订单版本投影；已提交观察返回原事实，不重复现金动作。"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from decimal import localcontext
from typing import Literal

from packages.core_v3.errors import ErrorCode
from packages.core_v3.paper import execution_storage, order_oco, order_storage, storage
from packages.core_v3.paper.execution_models import PaperBar
from packages.core_v3.paper.fill_records import ExecutionResult, FrozenFillCandidate, PaperFill
from packages.core_v3.paper.ledger import entry_row, mismatch, order_entry
from packages.core_v3.paper.models import PAPER_CONTEXT, decimal_text, digest, number
from packages.core_v3.paper.order_models import OrderState, OrderStatus, PaperOrder

type Action = Literal["wait", "trigger", "fill", "expired", "rejected"]


def operation(candidate: FrozenFillCandidate) -> str:
    return "paper-observation:" + digest(
        {
            "order_id": candidate.order_id,
            "observation_id": candidate.bar_observation_id,
            "open_at": candidate.open_at.isoformat(),
        }
    )


def existing(
    db: sqlite3.Connection, order: PaperOrder, candidate: FrozenFillCandidate
) -> ExecutionResult | None:
    if storage.read_account(db, candidate.account_id) is None:
        raise mismatch("paper_account_missing")
    previous = next(
        (
            event
            for event in order_storage.read_events(db, order.order_id)
            if event.operation_id == operation(candidate)
        ),
        None,
    )
    if previous is None:
        return None
    fills = execution_storage.read_fills(db, order.order_id, candidate.account_id)
    fill = next((item for item in fills if item.ledger_sequence == previous.ledger_sequence), None)
    if (previous.kind == "filled") != (fill is not None):
        raise mismatch("order_event_fill_missing_or_mismatched")
    action: Action = (
        "fill"
        if fill
        else "trigger"
        if previous.kind == "triggered"
        else "expired"
        if previous.kind == "expired"
        else "rejected"
        if previous.kind == "rejected"
        else "wait"
    )
    return ExecutionResult(
        order=PaperOrder(frozen=order.frozen, event=previous),
        action=action,
        fill=fill,
        error_code=ErrorCode(previous.reason) if action == "rejected" else None,
    )


@dataclass(frozen=True)
class Transition:
    action: Action
    state: OrderState
    kind: str


def _transition(
    order: PaperOrder,
    candidate: FrozenFillCandidate,
    bar: PaperBar,
    now: datetime,
    fill: PaperFill | None,
    error: ErrorCode | None,
) -> Transition:
    decision, old = candidate.decision, order.event.state
    updates: dict[str, object] = {"version": order.version + 1}
    status: OrderStatus = old.status
    action: Action = "wait"
    kind = "observed"
    if now >= order.frozen.command.expires_at or decision.reason == "expired_cancel_required":
        status, action, kind = "expired", "expired", "expired"
    elif error is not None:
        status, action, kind = "rejected", "rejected", "rejected"
    elif fill is not None:
        status, action, kind = "filled", "fill", "filled"
        updates.update({"filled_contracts": old.requested_contracts, "remaining_contracts": "0"})
    elif decision.action == "trigger":
        status, action, kind = "triggered", "trigger", "triggered"
        updates.update({"triggered_at": now, "cursor_close_at": None})
    elif (
        decision.reason != "before_activation_or_already_observed"
        and not decision.reason.startswith("oco_")
    ):
        updates["cursor_close_at"] = bar.close_at
    updates.update(
        {
            "status": status,
            "reserved": "0" if status in {"filled", "expired", "rejected"} else old.reserved,
        }
    )
    state = OrderState.model_validate({**old.model_dump(mode="python"), **updates})
    return Transition(action, state, kind)


def _release(
    db: sqlite3.Connection, order: PaperOrder, candidate: FrozenFillCandidate, now: datetime
) -> None:
    if not number(order.reserved):
        return
    account = storage.read_account(db, candidate.account_id)
    if account is None:
        raise mismatch("paper_account_missing")
    with localcontext(PAPER_CONTEXT):
        released = decimal_text(-number(order.reserved))
    entry = order_entry(
        account,
        operation_id="release:" + operation(candidate),
        order_id=order.order_id,
        reserve_delta=released,
        recorded_at=now,
    )
    db.execute("INSERT INTO paper_ledger VALUES (?,?,?,?,?,?,?,?)", entry_row(entry))


def commit_event(
    db: sqlite3.Connection,
    order: PaperOrder,
    candidate: FrozenFillCandidate,
    bar: PaperBar,
    now: datetime,
    fill: PaperFill | None,
    error: ErrorCode | None,
) -> ExecutionResult:
    transition = _transition(order, candidate, bar, now, fill, error)
    if transition.action in {"expired", "rejected"}:
        _release(db, order, candidate, now)
    if transition.action in {"fill", "trigger"}:
        order_oco.cancel_peers(db, order, operation_id=operation(candidate), now=now)
    account = storage.read_account(db, candidate.account_id)
    if account is None:
        raise mismatch("paper_account_missing")
    completed = order_storage.append_event(
        db,
        frozen=order.frozen,
        state=transition.state,
        operation_id=operation(candidate),
        kind=transition.kind,
        ledger_sequence=fill.ledger_sequence if fill else account.ledger_sequence,
        recorded_at=now,
        reason=candidate.decision.reason if error is None else error.value,
        observation_id=bar.artifact_observation_id,
    )
    return ExecutionResult(order=completed, action=transition.action, fill=fill, error_code=error)
