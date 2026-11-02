"""Bounded retries for pristine SQLite writer acquisition on the positioning lane."""

from __future__ import annotations

import asyncio
import math
import sqlite3
from collections.abc import Awaitable, Callable, Generator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, SessionTransaction

from ..persistence.sqlite_busy import is_sqlite_initial_begin_busy

Checkpoint = Callable[[], datetime]
Writer = Callable[[Session], datetime | None]


class DatabasePort(Protocol):
    def session(self) -> AbstractContextManager[Session]: ...


class StorageRetryDeadline(RuntimeError):
    pass


class StorageRetryClockInvalid(RuntimeError):
    pass


class StorageRetryGuard(RuntimeError):
    pass


class CollectionWriteWindow:
    def __init__(
        self,
        started_at: datetime,
        *,
        monotonic_started: float,
        clock: Callable[[], datetime],
        monotonic: Callable[[], float],
        interval_seconds: int = 300,
    ) -> None:
        if (
            started_at.utcoffset() is None
            or interval_seconds <= 0
            or not math.isfinite(monotonic_started)
        ):
            raise StorageRetryClockInvalid("positioning_storage_window_invalid")
        self.started_at, self.monotonic_started = started_at, monotonic_started
        self.deadline_at = started_at + timedelta(seconds=interval_seconds)
        self.monotonic_deadline = monotonic_started + interval_seconds
        self.clock, self.monotonic = clock, monotonic
        self.last_utc, self.last_monotonic = started_at, monotonic_started

    def read(self) -> tuple[datetime, float]:
        now, mono = self.clock(), self.monotonic()
        if (
            now.utcoffset() is None
            or not math.isfinite(mono)
            or now < self.last_utc
            or mono < self.last_monotonic
        ):
            raise StorageRetryClockInvalid("positioning_storage_clock_regressed")
        self.last_utc, self.last_monotonic = now, mono
        return now, mono

    def operation(
        self, *, lease_expires_at: datetime | None = None, plan_expires_at: datetime | None = None
    ) -> OperationBudget:
        now, mono = self.read()
        caps = [self.deadline_at]
        for cap in (lease_expires_at, plan_expires_at):
            if cap is not None:
                if cap.utcoffset() is None:
                    raise StorageRetryClockInvalid("positioning_storage_cap_timezone_required")
                caps.append(cap)
        deadline = min(caps)
        monotonic_deadline = min(
            self.monotonic_deadline,
            self.monotonic_started + (deadline - self.started_at).total_seconds(),
            mono + (deadline - now).total_seconds(),
        )
        return OperationBudget(self, deadline, monotonic_deadline)


@dataclass(frozen=True)
class OperationBudget:
    window: CollectionWriteWindow
    deadline_at: datetime
    monotonic_deadline: float

    def remaining(self) -> float:
        now, mono = self.window.read()
        left = min((self.deadline_at - now).total_seconds(), self.monotonic_deadline - mono)
        if left <= 0:
            raise StorageRetryDeadline("positioning_storage_original_deadline_elapsed")
        return left

    def checkpoint(self) -> datetime:
        self.remaining()
        return self.window.last_utc


@dataclass(frozen=True)
class _ProbeState:
    session: Session
    connection: Connection
    transaction: SessionTransaction
    native: sqlite3.Connection
    total_changes: int
    timeout_ms: int


class _ProbeBusy(RuntimeError):
    def __init__(self, state: _ProbeState, source: Exception) -> None:
        super().__init__("positioning_initial_begin_busy_before_cleanup")
        self.state, self.source = state, source


class InitialBusy(RuntimeError):
    """Internal proof minted only after the session context closed successfully."""

    def __init__(self, proof: _ProbeBusy) -> None:
        super().__init__("positioning_initial_begin_busy_after_cleanup")
        self.original_timeout_ms = proof.state.timeout_ms


def _pristine(state: _ProbeState, *, in_transaction: bool) -> None:
    session, connection, native = state.session, state.connection, state.native
    if (
        session.connection() is not connection
        or connection.connection.driver_connection is not native
        or session.get_transaction() is not state.transaction
        or native.in_transaction != in_transaction
        or native.total_changes != state.total_changes
        or session.new
        or session.dirty
        or session.deleted
        or session.get_nested_transaction() is not None
        or connection.in_nested_transaction()
    ):
        raise StorageRetryGuard("positioning_initial_writer_state_changed")


def _fresh_state(session: Session) -> _ProbeState:
    if (
        session.in_transaction()
        or session.get_nested_transaction() is not None
        or session.new
        or session.dirty
        or session.deleted
    ):
        raise StorageRetryGuard("positioning_writer_requires_fresh_session")
    connection = session.connection()
    native = connection.connection.driver_connection
    transaction = session.get_transaction()
    if not isinstance(native, sqlite3.Connection) or transaction is None or native.in_transaction:
        raise StorageRetryGuard("positioning_writer_requires_fresh_sqlite")
    row = native.execute("PRAGMA busy_timeout").fetchone()
    if row is None or type(row[0]) is not int or not 0 <= row[0] <= 2_147_483_647:
        raise StorageRetryGuard("positioning_writer_timeout_invalid")
    state = _ProbeState(session, connection, transaction, native, native.total_changes, row[0])
    _pristine(state, in_transaction=False)
    return state


def _restore_timeout(state: _ProbeState) -> None:
    try:
        state.native.execute(f"PRAGMA busy_timeout={state.timeout_ms}")
        if state.native.execute("PRAGMA busy_timeout").fetchone() != (state.timeout_ms,):
            raise StorageRetryGuard("positioning_writer_timeout_restore_mismatch")
    except Exception as error:
        try:
            state.connection.invalidate()
        except Exception as invalidation_error:
            error.add_note(type(invalidation_error).__name__)
        # No typed busy identity exists yet. Cleanup failure is never retried.
        raise StorageRetryGuard("positioning_writer_timeout_restore_failed") from error


def fresh_initial_begin_probe(session: Session, *, checkpoint: Checkpoint) -> datetime:
    checkpoint()
    if session.bind is not None and session.bind.dialect.name != "sqlite":
        return checkpoint()
    state = _fresh_state(session)
    failure: Exception | None = None
    try:
        state.native.execute("PRAGMA busy_timeout=0")
        try:
            session.execute(text("BEGIN IMMEDIATE"))
        except Exception as error:
            failure = error
    finally:
        _restore_timeout(state)
    if failure is not None:
        if not is_sqlite_initial_begin_busy(failure):
            raise failure
        _pristine(state, in_transaction=False)
        raise _ProbeBusy(state, failure) from failure
    _pristine(state, in_transaction=True)
    return checkpoint()  # One validated writer/decision time; no second business clock read.


def _closed_after_busy(proof: _ProbeBusy) -> None:
    state, session = proof.state, proof.state.session
    if (
        not state.connection.closed
        or session.in_transaction()
        or session.get_nested_transaction() is not None
        or session.new
        or session.dirty
        or session.deleted
    ):
        raise StorageRetryGuard("positioning_initial_busy_cleanup_unconfirmed")


@contextmanager
def initial_writer_session(database: DatabasePort) -> Generator[Session, None, None]:
    pending: _ProbeBusy | None = None
    try:
        with database.session() as session:
            try:
                yield session
            except _ProbeBusy as error:
                pending = error
                raise
    except _ProbeBusy as error:
        if error is not pending:
            raise StorageRetryGuard("positioning_initial_busy_cleanup_failed") from error
        _closed_after_busy(error)
        raise InitialBusy(error) from error


async def retry_initial_begin[T](
    operation: Callable[[Checkpoint], T],
    *,
    window: CollectionWriteWindow,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    lease_expires_at: datetime | None = None,
    plan_expires_at: datetime | None = None,
) -> T:
    budget = window.operation(lease_expires_at=lease_expires_at, plan_expires_at=plan_expires_at)
    frozen = 0
    for attempt in range(1024):
        budget.checkpoint()
        try:
            return operation(budget.checkpoint)
        except InitialBusy:
            remaining = budget.remaining()
        before = (window.last_utc, window.last_monotonic)
        delay = min(0.05 * 2 ** min(attempt, 5), 1.0, remaining)
        await sleep(delay)  # No connection, transaction, thread or child held here.
        budget.checkpoint()
        after = (window.last_utc, window.last_monotonic)
        frozen = frozen + 1 if after == before else 0
        if frozen >= 3:
            raise StorageRetryClockInvalid("positioning_storage_clock_no_progress")
    raise StorageRetryGuard("positioning_storage_attempt_guard_exhausted")
