"""PAPER 账户与唯一初始贷记共用事务，不提供绕过订单的仓位写入方法。"""

import hashlib
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from decimal import localcontext
from pathlib import Path
from typing import cast

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper.ledger import (
    LedgerEntry,
    LedgerRow,
    entry_row,
    initial_entry,
    mismatch,
    verify_entries,
)
from packages.core_v3.paper.models import (
    PAPER_CONTEXT,
    AccountIdentity,
    PaperAccount,
    canonical_bytes,
    creation_payload,
    decimal_text,
    digest,
    number,
    utc,
)
from packages.core_v3.paper.position import PaperPosition
from packages.core_v3.paper.schema import SCHEMA_STATEMENTS

type AccountRow = tuple[str, str, str, str, str, str]
type PositionRow = tuple[str, str, int, int, str, str, str]
POSITION_IDENTITY_FIELDS = {
    "schema_version",
    "account_id",
    "position_id",
    "symbol",
    "side",
    "quantity_currency",
    "quantity_unit",
    "opened_at",
    "opening_order_id",
    "opening_fill_id",
    "report_id",
    "plan_sha256",
    "instrument_observation_id",
}


def connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys=ON")
    return db


def initialize(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        for statement in SCHEMA_STATEMENTS:
            db.execute(statement)


def invalid(account_id: str, reason: str) -> CoreError:
    return CoreError(
        ErrorCode.STAGE_TRANSITION_INVALID,
        "PAPER 账户不存在或创建身份冲突。",
        account_id=account_id,
        reason=reason,
    )


def read_identity(db: sqlite3.Connection, account_id: str) -> AccountIdentity | None:
    row = cast(
        AccountRow | None,
        db.execute(
            "SELECT account_id,currency,initial_balance,created_at,creation_command_id,"
            "creation_payload_sha256 FROM paper_accounts WHERE account_id=?",
            (account_id,),
        ).fetchone(),
    )
    if row is None:
        return None
    try:
        identity = AccountIdentity.model_validate(
            {
                "account_id": row[0],
                "currency": row[1],
                "initial_balance": row[2],
                "created_at": datetime.fromisoformat(row[3]),
                "creation_command_id": row[4],
                "creation_payload_sha256": row[5],
            }
        )
        if identity.creation_payload_sha256 != digest(creation_payload(account_id, row[4])):
            raise mismatch("creation_identity_changed")
        return identity
    except ValueError as error:
        raise mismatch("invalid_account_identity") from error


def read_ledger(db: sqlite3.Connection, identity: AccountIdentity) -> tuple[LedgerEntry, ...]:
    rows = cast(
        list[LedgerRow],
        db.execute(
            "SELECT account_id,sequence,operation_id,recorded_at,payload_json,payload_sha256,"
            "previous_hash,entry_hash FROM paper_ledger WHERE account_id=? ORDER BY sequence",
            (identity.account_id,),
        ).fetchall(),
    )
    return verify_entries(identity, rows)


def account_state(identity: AccountIdentity, entries: tuple[LedgerEntry, ...]) -> PaperAccount:
    with localcontext(PAPER_CONTEXT):
        wallet = decimal_text(
            sum((number(entry.cash_delta) for entry in entries), start=number("0"))
        )
        reserve = decimal_text(
            sum((number(entry.reserve_delta or "0") for entry in entries), start=number("0"))
        )
    return PaperAccount(
        **identity.model_dump(),
        wallet_balance=wallet,
        order_margin=reserve,
        ledger_sequence=entries[-1].sequence,
        ledger_hash=entries[-1].entry_hash,
        ledger_recorded_at=entries[-1].recorded_at if entries[-1].sequence else None,
    )


def read_account(
    db: sqlite3.Connection, account_id: str, *, as_of: datetime | None = None
) -> PaperAccount | None:
    identity = read_identity(db, account_id)
    if identity is None:
        return None
    entries = read_ledger(db, identity)
    if as_of is not None:
        boundary = utc(as_of)
        if boundary < identity.created_at:
            raise invalid(account_id, "account_not_created_yet")
        entries = tuple(entry for entry in entries if entry.recorded_at <= boundary)
    return account_state(identity, entries)


def create_account(
    db: sqlite3.Connection,
    account_id: str,
    command_id: str,
    clock: Callable[[], datetime],
) -> PaperAccount:
    payload_sha = digest(creation_payload(account_id, command_id))
    existing = read_account(db, account_id)
    if existing is not None:
        if (
            existing.creation_command_id != command_id
            or existing.creation_payload_sha256 != payload_sha
        ):
            raise invalid(account_id, "creation_identity_conflict")
        return existing
    if db.execute(
        "SELECT 1 FROM paper_accounts WHERE creation_command_id=?", (command_id,)
    ).fetchone():
        raise invalid(account_id, "creation_command_already_used")
    identity = AccountIdentity(
        account_id=account_id,
        currency="USDT",
        initial_balance="10000",
        created_at=utc(clock()),
        creation_command_id=command_id,
        creation_payload_sha256=payload_sha,
    )
    db.execute(
        "INSERT INTO paper_accounts VALUES (?,?,?,?,?,?)",
        (
            account_id,
            "USDT",
            "10000",
            identity.created_at.isoformat(),
            command_id,
            payload_sha,
        ),
    )
    entry = initial_entry(identity)
    db.execute("INSERT INTO paper_ledger VALUES (?,?,?,?,?,?,?,?)", entry_row(entry))
    return account_state(identity, (entry,))


def _position(row: PositionRow, account: PaperAccount) -> PaperPosition:
    account_id, position_id, version, ledger_seq, recorded_at, raw, payload_sha = row
    try:
        state = PaperPosition.model_validate_json(raw)
        if (
            hashlib.sha256(raw.encode()).hexdigest() != payload_sha
            or canonical_bytes(state.model_dump(mode="json")).decode() != raw
            or (account_id, position_id, version, ledger_seq, recorded_at)
            != (
                state.account_id,
                state.position_id,
                state.version,
                state.ledger_sequence,
                state.recorded_at.isoformat(),
            )
            or state.account_id != account.account_id
            or state.ledger_sequence > account.ledger_sequence
            or state.opened_at < account.created_at
        ):
            raise mismatch("position_metadata_or_hash")
        return state
    except ValueError as error:
        raise mismatch("position_payload_invalid") from error


def read_positions(
    db: sqlite3.Connection,
    account: PaperAccount,
    *,
    as_of: datetime | None,
    include_closed: bool,
) -> tuple[PaperPosition, ...]:
    rows = cast(
        list[PositionRow],
        db.execute(
            "SELECT account_id,position_id,version,ledger_sequence,recorded_at,payload_json,"
            "payload_sha256 FROM paper_positions WHERE account_id=? ORDER BY position_id,version",
            (account.account_id,),
        ).fetchall(),
    )
    current: dict[str, PaperPosition] = {}
    seen: dict[str, PaperPosition] = {}
    complete_account = read_account(db, account.account_id)
    if complete_account is None:
        raise mismatch("position_account_missing")
    for row in rows:
        state = _position(row, complete_account)
        prior = seen.get(state.position_id)
        if state.version != (1 if prior is None else prior.version + 1):
            raise mismatch("position_version_gap")
        if prior is not None:
            before = prior.model_dump(mode="json", include=POSITION_IDENTITY_FIELDS)
            after = state.model_dump(mode="json", include=POSITION_IDENTITY_FIELDS)
            if (
                state.recorded_at < prior.recorded_at
                or prior.status == "closed"
                or state.ledger_sequence < prior.ledger_sequence
                or canonical_bytes(before) != canonical_bytes(after)
            ):
                raise mismatch("position_history_changed")
        seen[state.position_id] = state
        if as_of is None or state.recorded_at <= as_of:
            if state.ledger_sequence > account.ledger_sequence:
                raise mismatch("position_prefix_ledger_mismatch")
            current[state.position_id] = state
    return tuple(state for state in current.values() if include_closed or state.status == "open")
