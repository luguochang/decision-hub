"""每次纸成交保留独立quote成本，不用显示均价重建现金盈亏。"""

import hashlib
import sqlite3
from datetime import datetime
from decimal import localcontext
from typing import cast

from packages.core_v3.paper.fill_math import allocate_cost_basis
from packages.core_v3.paper.fill_records import LotState
from packages.core_v3.paper.ledger import mismatch
from packages.core_v3.paper.models import PAPER_CONTEXT, canonical_bytes, decimal_text, number


def read_lots(db: sqlite3.Connection, account_id: str, position_id: str) -> tuple[LotState, ...]:
    rows = cast(
        list[tuple[str, int, int, str, str]],
        db.execute(
            "SELECT lot_id,version,ledger_sequence,payload_json,payload_sha256 FROM paper_lots "
            "WHERE account_id=? AND position_id=? ORDER BY lot_id,version",
            (account_id, position_id),
        ).fetchall(),
    )
    current: dict[str, LotState] = {}
    for lot_id, version, ledger_sequence, raw, sha in rows:
        lot = LotState.model_validate_json(raw)
        previous = current.get(lot_id)
        if (
            hashlib.sha256(raw.encode()).hexdigest() != sha
            or canonical_bytes(lot.model_dump(mode="json")).decode() != raw
            or (lot.account_id, lot.position_id, lot.lot_id, lot.version, lot.ledger_sequence)
            != (account_id, position_id, lot_id, version, ledger_sequence)
            or version != (1 if previous is None else previous.version + 1)
            or (
                previous is not None
                and (
                    lot.opening_fill_id != previous.opening_fill_id
                    or lot.opened_at != previous.opened_at
                    or lot.recorded_at < previous.recorded_at
                    or number(lot.quantity_base) > number(previous.quantity_base)
                    or number(lot.quote_cost_basis) > number(previous.quote_cost_basis)
                )
            )
        ):
            raise mismatch("lot_identity_or_version")
        current[lot_id] = lot
    return tuple(sorted(current.values(), key=lambda item: (item.opened_at, item.lot_id)))


def append_lot(db: sqlite3.Connection, lot: LotState) -> None:
    raw = canonical_bytes(lot.model_dump(mode="json"))
    db.execute(
        "INSERT INTO paper_lots VALUES (?,?,?,?,?,?,?)",
        (
            lot.lot_id,
            lot.account_id,
            lot.position_id,
            lot.version,
            lot.ledger_sequence,
            raw.decode(),
            hashlib.sha256(raw).hexdigest(),
        ),
    )


def reduce_lots(
    db: sqlite3.Connection,
    *,
    account_id: str,
    position_id: str,
    side: str,
    quantity_base: str,
    price: str,
    ledger_sequence: int,
    recorded_at: datetime,
) -> tuple[tuple[LotState, ...], str, str]:
    remaining = number(quantity_base)
    released = realized = number("0")
    updates: list[LotState] = []
    with localcontext(PAPER_CONTEXT):
        for lot in read_lots(db, account_id, position_id):
            if remaining == 0:
                break
            size = min(remaining, number(lot.quantity_base))
            if size == 0:
                continue
            allocation = allocate_cost_basis(
                side=side,
                quantity_base=lot.quantity_base,
                quote_cost_basis=lot.quote_cost_basis,
                reduce_quantity=decimal_text(size),
                exit_price=price,
            )
            updates.append(
                lot.model_copy(
                    update={
                        "version": lot.version + 1,
                        "ledger_sequence": ledger_sequence,
                        "recorded_at": recorded_at,
                        "quantity_base": allocation.remaining_quantity,
                        "quote_cost_basis": allocation.remaining_cost,
                    }
                )
            )
            remaining -= size
            released += number(allocation.released_cost)
            realized += number(allocation.realized_pnl)
        if remaining != 0:
            raise mismatch("reduce_lot_quantity_missing")
    return tuple(updates), decimal_text(released), decimal_text(realized)
