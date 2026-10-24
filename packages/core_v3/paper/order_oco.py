"""已持久化保护单同组仲裁，stop-first只标保守政策而不编造bar内顺序。"""

import sqlite3
from datetime import datetime
from decimal import localcontext

from packages.core_v3.paper import order_storage, storage
from packages.core_v3.paper.execution_models import BarDecision, PaperBar, PaperOrderTerms
from packages.core_v3.paper.execution_policy import evaluate_bar
from packages.core_v3.paper.ledger import entry_row, mismatch, order_entry
from packages.core_v3.paper.models import PAPER_CONTEXT, decimal_text, digest, number
from packages.core_v3.paper.order_models import PaperOrder


def terms(order: PaperOrder) -> PaperOrderTerms:
    command, state = order.frozen.command, order.event.state
    buy = (command.side == "long") != command.reduce_only
    return PaperOrderTerms(
        order_id=order.order_id,
        symbol=order.frozen.instrument.instrument.symbol,
        action="buy" if buy else "sell",
        kind=command.kind,
        quantity_contracts=state.remaining_contracts,
        activation_at=order.frozen.confirmed_at,
        expires_at=command.expires_at,
        limit_price=command.limit_price,
        trigger_price=command.trigger_price,
        trigger_operator=command.trigger_operator,
        triggered_at=state.triggered_at,
        cursor_close_at=state.cursor_close_at,
    )


def group_orders(db: sqlite3.Connection, order: PaperOrder) -> tuple[PaperOrder, ...]:
    group = order.frozen.command.oco_group_id
    if group is None:
        return ()
    rows = db.execute(
        "SELECT order_id FROM paper_orders "
        "WHERE json_extract(frozen_json,'$.command.oco_group_id')=?",
        (group,),
    ).fetchall()
    result: list[PaperOrder] = []
    for row in rows:
        peer = order_storage.read_order(db, row[0])
        if peer is None or (peer.frozen.command.account_id, peer.frozen.position_id) != (
            order.frozen.command.account_id,
            order.frozen.position_id,
        ):
            raise mismatch("oco_foreign_position_or_account")
        result.append(peer)
    return tuple(result)


def decide(db: sqlite3.Connection, order: PaperOrder, bar: PaperBar, now: datetime) -> BarDecision:
    decision = evaluate_bar(terms(order), bar, order.frozen.policy, as_of=now)
    if decision.action != "trigger" or order.frozen.command.oco_group_id is None:
        return decision
    hits = [
        peer
        for peer in group_orders(db, order)
        if peer.status == "queued"
        and evaluate_bar(terms(peer), bar, peer.frozen.policy, as_of=now).action == "trigger"
    ]
    hits.sort(key=lambda peer: (peer.frozen.command.kind != "stop_market", peer.order_id))
    if not hits:
        raise mismatch("oco_trigger_missing")
    if hits[0].order_id != order.order_id:
        return decision.model_copy(
            update={
                "action": "wait",
                "triggered_at": None,
                "reason": "oco_stop_priority_ambiguous" if len(hits) > 1 else "oco_peer_priority",
            }
        )
    if len(hits) > 1:
        return decision.model_copy(update={"reason": "ambiguous_stop_first_unordered_ohlc"})
    return decision


def cancel_peers(
    db: sqlite3.Connection, order: PaperOrder, *, operation_id: str, now: datetime
) -> int:
    account_id = order.frozen.command.account_id
    for peer in group_orders(db, order):
        if peer.order_id == order.order_id or peer.status not in {"queued", "triggered"}:
            continue
        account = storage.read_account(db, account_id)
        if account is None:
            raise mismatch("oco_account_missing")
        peer_operation = "oco-cancel:" + digest({"trigger": operation_id, "peer": peer.order_id})
        sequence = account.ledger_sequence
        if number(peer.reserved):
            with localcontext(PAPER_CONTEXT):
                released = decimal_text(-number(peer.reserved))
            entry = order_entry(
                account,
                operation_id=peer_operation,
                order_id=peer.order_id,
                reserve_delta=released,
                recorded_at=now,
            )
            db.execute("INSERT INTO paper_ledger VALUES (?,?,?,?,?,?,?,?)", entry_row(entry))
            sequence = entry.sequence
        state = peer.event.state.model_copy(
            update={"version": peer.version + 1, "status": "cancelled", "reserved": "0"}
        )
        order_storage.append_event(
            db,
            frozen=peer.frozen,
            state=state,
            operation_id=peer_operation,
            kind="cancelled",
            ledger_sequence=sequence,
            recorded_at=now,
            reason="oco_peer_triggered",
        )
    account = storage.read_account(db, account_id)
    if account is None:
        raise mismatch("oco_account_missing")
    return account.ledger_sequence
