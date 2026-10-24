"""成交与账本互相绑定；未完成事务不会暴露半笔费用或半个持仓。"""

import hashlib
import sqlite3
from typing import cast

from packages.core_v3.paper.fill_records import PaperFill
from packages.core_v3.paper.ledger import LedgerEntry, LedgerPayload, mismatch
from packages.core_v3.paper.models import canonical_bytes
from packages.core_v3.paper.position import PaperPosition


def insert_fill(db: sqlite3.Connection, fill: PaperFill) -> None:
    raw = canonical_bytes(fill.model_dump(mode="json"))
    db.execute(
        "INSERT INTO paper_execution_fills VALUES (?,?,?,?,?,?,?,?,?)",
        (
            fill.fill_id,
            fill.account_id,
            fill.order_id,
            fill.position_id,
            fill.ledger_sequence,
            fill.bar_observation_id,
            "reduce" if fill.reduce_only else "open",
            raw.decode(),
            hashlib.sha256(raw).hexdigest(),
        ),
    )


def read_fills(db: sqlite3.Connection, order_id: str, account_id: str) -> tuple[PaperFill, ...]:
    rows = cast(
        list[tuple[str, str, int, str, str, str, str]],
        db.execute(
            "SELECT fill_id,position_id,ledger_sequence,bar_observation_id,purpose,"
            "payload_json,payload_sha256 "
            "FROM paper_execution_fills WHERE order_id=? AND account_id=? ORDER BY ledger_sequence",
            (order_id, account_id),
        ).fetchall(),
    )
    result: list[PaperFill] = []
    for fill_id, position, ledger, observation, purpose, raw, sha in rows:
        fill = PaperFill.model_validate_json(raw)
        if (
            canonical_bytes(fill.model_dump(mode="json")).decode() != raw
            or hashlib.sha256(raw.encode()).hexdigest() != sha
            or (
                fill.fill_id,
                fill.account_id,
                fill.order_id,
                fill.position_id,
                fill.ledger_sequence,
                fill.bar_observation_id,
                "reduce" if fill.reduce_only else "open",
            )
            != (fill_id, account_id, order_id, position, ledger, observation, purpose)
        ):
            raise mismatch("fill_identity_or_hash")
        row = db.execute(
            "SELECT payload_json,entry_hash FROM paper_ledger WHERE account_id=? AND sequence=?",
            (account_id, ledger),
        ).fetchone()
        if row is None:
            raise mismatch("fill_ledger_missing")
        payload = LedgerPayload.model_validate_json(row[0])
        entry = LedgerEntry(**payload.model_dump(mode="python"), entry_hash=row[1])
        if (
            entry.kind,
            entry.order_id,
            entry.fill_id,
            entry.fee,
            entry.realized_pnl,
            entry.recorded_at,
        ) != ("fill", order_id, fill_id, fill.fee, fill.realized_pnl, fill.recorded_at):
            raise mismatch("fill_ledger_binding")
        result.append(fill)
    return tuple(result)


def append_position(db: sqlite3.Connection, position: PaperPosition) -> None:
    raw = canonical_bytes(position.model_dump(mode="json"))
    db.execute(
        "INSERT INTO paper_positions VALUES (?,?,?,?,?,?,?)",
        (
            position.account_id,
            position.position_id,
            position.version,
            position.ledger_sequence,
            position.recorded_at.isoformat(),
            raw.decode(),
            hashlib.sha256(raw).hexdigest(),
        ),
    )
