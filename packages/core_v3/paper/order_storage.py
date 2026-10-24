"""订单原件与哈希版本同账户账本提交；读取不信可变调用者状态。"""

import hashlib
import sqlite3
from datetime import datetime
from typing import cast

from packages.core_v3.paper.ledger import mismatch
from packages.core_v3.paper.models import EMPTY_HASH, canonical_bytes, digest
from packages.core_v3.paper.order_models import FrozenOrder, OrderEvent, OrderState, PaperOrder


def read_order(db: sqlite3.Connection, order_id: str) -> PaperOrder | None:
    row = cast(
        tuple[str, str, str, str, str] | None,
        db.execute(
            "SELECT account_id,command_id,command_sha256,frozen_json,frozen_sha256 "
            "FROM paper_orders WHERE order_id=?",
            (order_id,),
        ).fetchone(),
    )
    if row is None:
        return None
    account, command, command_sha, raw, frozen_sha = row
    frozen = FrozenOrder.model_validate_json(raw)
    if (
        canonical_bytes(frozen.model_dump(mode="json")).decode() != raw
        or hashlib.sha256(raw.encode()).hexdigest() != frozen_sha
        or (
            frozen.command.account_id,
            frozen.command.command_id,
            digest(frozen.command.model_dump(mode="json")),
        )
        != (account, command, command_sha)
        or frozen.command.order_id != order_id
    ):
        raise mismatch("order_frozen_identity")
    events = read_events(db, order_id)
    if not events:
        raise mismatch("order_confirmation_missing")
    _bound_events(db, frozen, events)
    return PaperOrder(frozen=frozen, event=events[-1])


def _bound_events(
    db: sqlite3.Connection, frozen: FrozenOrder, events: tuple[OrderEvent, ...]
) -> None:
    if events[0].kind != "confirmed" or events[0].state.status != "queued":
        raise mismatch("order_confirmation_missing")
    for event in events:
        row = db.execute(
            "SELECT recorded_at FROM paper_ledger WHERE account_id=? AND sequence=?",
            (frozen.command.account_id, event.ledger_sequence),
        ).fetchone()
        if (
            row is None
            or event.state.requested_contracts != frozen.command.requested_contracts
            or event.recorded_at < frozen.confirmed_at
            or event.recorded_at < datetime.fromisoformat(row[0])
        ):
            raise mismatch("order_command_or_ledger_binding")


def read_events(db: sqlite3.Connection, order_id: str) -> tuple[OrderEvent, ...]:
    rows = cast(
        list[tuple[int, str, int, str, str, str, str, str]],
        db.execute(
            "SELECT sequence,operation_id,ledger_sequence,recorded_at,payload_json,payload_sha256,"
            "previous_hash,entry_hash "
            "FROM paper_order_events WHERE order_id=? ORDER BY sequence",
            (order_id,),
        ).fetchall(),
    )
    result: list[OrderEvent] = []
    previous = EMPTY_HASH
    for index, row in enumerate(rows):
        sequence, operation, ledger, recorded, raw, hashed, prior, entry_hash = row
        event = OrderEvent.model_validate_json(raw)
        body = event.model_dump(mode="json", exclude={"entry_hash"})
        if (
            canonical_bytes(event.model_dump(mode="json")).decode() != raw
            or hashlib.sha256(raw.encode()).hexdigest() != hashed
            or digest(body) != entry_hash
            or (
                event.order_id,
                event.sequence,
                event.operation_id,
                event.ledger_sequence,
                event.recorded_at.isoformat(),
                event.previous_hash,
                event.entry_hash,
            )
            != (order_id, sequence, operation, ledger, recorded, prior, entry_hash)
            or sequence != index
            or event.state.order_id != order_id
            or event.state.version != index + 1
            or prior != previous
            or (result and event.recorded_at < result[-1].recorded_at)
        ):
            raise mismatch("order_event_identity_or_chain")
        result.append(event)
        previous = event.entry_hash
    return tuple(result)


def insert_frozen(db: sqlite3.Connection, frozen: FrozenOrder) -> None:
    raw = canonical_bytes(frozen.model_dump(mode="json"))
    command = frozen.command
    db.execute(
        "INSERT INTO paper_orders VALUES (?,?,?,?,?,?)",
        (
            command.order_id,
            command.account_id,
            command.command_id,
            digest(command.model_dump(mode="json")),
            raw.decode(),
            hashlib.sha256(raw).hexdigest(),
        ),
    )


def append_event(
    db: sqlite3.Connection,
    *,
    frozen: FrozenOrder,
    state: OrderState,
    operation_id: str,
    kind: str,
    ledger_sequence: int,
    recorded_at: datetime,
    reason: str,
    observation_id: str | None = None,
) -> PaperOrder:
    events = read_events(db, frozen.command.order_id)
    if events and recorded_at < events[-1].recorded_at:
        raise mismatch("order_clock_regressed")
    body = {
        "order_id": frozen.command.order_id,
        "sequence": len(events),
        "operation_id": operation_id,
        "kind": kind,
        "ledger_sequence": ledger_sequence,
        "recorded_at": recorded_at,
        "state": state,
        "observation_id": observation_id,
        "reason": reason,
        "previous_hash": EMPTY_HASH if not events else events[-1].entry_hash,
    }
    provisional = OrderEvent.model_validate({**body, "entry_hash": EMPTY_HASH})
    event = OrderEvent.model_validate(
        {**body, "entry_hash": digest(provisional.model_dump(mode="json", exclude={"entry_hash"}))}
    )
    raw = canonical_bytes(event.model_dump(mode="json"))
    db.execute(
        "INSERT INTO paper_order_events VALUES (?,?,?,?,?,?,?,?,?)",
        (
            event.order_id,
            event.sequence,
            event.operation_id,
            event.ledger_sequence,
            event.recorded_at.isoformat(),
            raw.decode(),
            hashlib.sha256(raw).hexdigest(),
            event.previous_hash,
            event.entry_hash,
        ),
    )
    return PaperOrder(frozen=frozen, event=event)
