"""内部确认事务的风险和预留投影，所有输入已由服务反查来源。"""

import sqlite3
from datetime import datetime
from decimal import localcontext

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper import order_storage, storage
from packages.core_v3.paper.fill_math import fee_for, margin_for
from packages.core_v3.paper.instrument import base_quantity
from packages.core_v3.paper.ledger import entry_row, order_entry
from packages.core_v3.paper.models import PAPER_CONTEXT, PaperAccount, decimal_text, number
from packages.core_v3.paper.order_models import FrozenOrder, OrderState, PaperOrder
from packages.core_v3.paper.order_validation import reject, verified_marks
from packages.core_v3.paper.position import PaperPosition
from packages.core_v3.paper.reduction_budget import available_after_exit
from packages.core_v3.paper.valuation import value_account
from packages.core_v3.research.artifacts import ArtifactStore


def checked_account(db: sqlite3.Connection, account_id: str, now: datetime) -> PaperAccount:
    account = storage.read_account(db, account_id)
    if (
        account is None
        or now < account.created_at
        or (account.ledger_recorded_at is not None and now < account.ledger_recorded_at)
    ):
        raise reject("paper_account_missing_or_clock_regressed")
    return account


def unused_command(db: sqlite3.Connection, command_id: str) -> None:
    if any(
        db.execute(f"SELECT 1 FROM {table} WHERE {column}=?", (command_id,)).fetchone()
        for table, column in (
            ("paper_orders", "command_id"),
            ("paper_order_events", "operation_id"),
            ("paper_ledger", "operation_id"),
        )
    ):
        raise reject("paper_command_used")


def _reduce_owner(
    positions: tuple[PaperPosition, ...], frozen: FrozenOrder, quantity: str
) -> PaperPosition:
    command = frozen.command
    owned = next(
        (position for position in positions if position.position_id == command.position_id), None
    )
    if (
        owned is None
        or (owned.side, owned.report_id, owned.plan_sha256, owned.instrument_observation_id)
        != (command.side, command.report_id, command.plan_sha256, command.instrument_observation_id)
        or number(quantity) > number(owned.quantity_base)
    ):
        raise reject("paper_reduce_position_identity_or_quantity")
    return owned


def _risk(
    db: sqlite3.Connection, frozen: FrozenOrder, artifacts: ArtifactStore
) -> tuple[PaperAccount, str]:
    command, now = frozen.command, frozen.confirmed_at
    account = checked_account(db, command.account_id, now)
    positions = storage.read_positions(db, account, as_of=None, include_closed=False)
    quantity = base_quantity(frozen.instrument.instrument, command.requested_contracts)
    reduced = _reduce_owner(positions, frozen, quantity) if command.reduce_only else None
    marks = verified_marks(artifacts, positions, command.mark_observation_ids, now)
    valuation = value_account(account, positions, marks, as_of=now)
    price = frozen.reference.raw[4]
    margin = (
        "0"
        if command.reduce_only
        else margin_for(quantity_base=quantity, price=price, leverage=command.leverage)
    )
    rate = (
        frozen.policy.fee_policy.taker_exit_rate
        if command.reduce_only
        else frozen.policy.fee_policy.taker_entry_rate
    )
    fee = fee_for(quantity_base=quantity, price=price, rate=rate)
    with localcontext(PAPER_CONTEXT):
        reserved = decimal_text(number(margin) + number(fee))
    insufficient = (
        available_after_exit(
            db, reduced, quantity, price, fee, marks[reduced.position_id], valuation
        )
        < 0
        if reduced is not None
        else number(valuation.available) < number(reserved)
    )
    if insufficient:
        raise CoreError(
            ErrorCode.PAPER_INSUFFICIENT_EQUITY, "PAPER 可用权益不足，不缩量或提高杠杆。"
        )
    return account, reserved


def confirm_order(
    db: sqlite3.Connection, frozen: FrozenOrder, artifacts: ArtifactStore
) -> PaperOrder:
    account, reserved = _risk(db, frozen, artifacts)
    command, now = frozen.command, frozen.confirmed_at
    ledger_seq = account.ledger_sequence
    if number(reserved):
        entry = order_entry(
            account,
            operation_id=command.command_id,
            order_id=command.order_id,
            reserve_delta=reserved,
            recorded_at=now,
        )
        db.execute("INSERT INTO paper_ledger VALUES (?,?,?,?,?,?,?,?)", entry_row(entry))
        ledger_seq = entry.sequence
    order_storage.insert_frozen(db, frozen)
    state = OrderState(
        order_id=command.order_id,
        version=1,
        status="queued",
        requested_contracts=command.requested_contracts,
        filled_contracts="0",
        remaining_contracts=command.requested_contracts,
        reserved=reserved,
        triggered_at=None,
        cursor_close_at=None,
    )
    return order_storage.append_event(
        db,
        frozen=frozen,
        state=state,
        operation_id=command.command_id,
        kind="confirmed",
        ledger_sequence=ledger_seq,
        recorded_at=now,
        reason="explicit_paper_confirmation",
    )
