"""SQLite contention, expiry and cleanup behavior against the real kernel APIs."""

from __future__ import annotations

import asyncio
import os
import sqlite3
import tempfile
import time
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from positioning_storage_retry_test_support import Clock, Database
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError


@pytest.fixture(autouse=True)
def private_fixture_root(tmp_path, monkeypatch):
    monkeypatch.setenv("T6_CANDIDATE_TEST_ROOT", str(tmp_path))


def load_candidate():
    from packages.kernel.decision_hub_kernel.application import positioning_storage_retry

    return positioning_storage_retry


class Fixture(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        base = Path(os.environ["T6_CANDIDATE_TEST_ROOT"]).resolve()
        if not base.is_absolute():
            raise RuntimeError("Absolute private fixture root required")
        base.mkdir(parents=True, exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(dir=base, prefix="portable-")
        self.sut = load_candidate()
        self.db = Database(Path(self.folder.name) / "private.sqlite3")
        self.clock = Clock()
        self.calls = []
        self.window = self.sut.CollectionWriteWindow(
            self.clock.start,
            monotonic_started=0,
            clock=self.clock.utc,
            monotonic=self.clock.monotonic,
        )

    def tearDown(self):
        self.db.engine.dispose()
        self.folder.cleanup()

    def locked(self):
        holder = self.db.engine.connect()
        holder.exec_driver_sql("BEGIN IMMEDIATE")
        return holder

    def operation(self, checkpoint):
        self.calls.append(self.clock.seconds)
        with self.sut.initial_writer_session(self.db) as session:
            started = time.perf_counter()
            try:
                self.sut.fresh_initial_begin_probe(session, checkpoint=checkpoint)
            finally:
                self.assertLess(
                    time.perf_counter() - started, 0.5, "BEGIN probe must not wait native5000ms"
                )
            self.assertEqual(
                session.connection()
                .connection.driver_connection.execute("PRAGMA busy_timeout")
                .fetchone(),
                (5000,),
            )
            session.execute(text("INSERT INTO items VALUES (1)"))
        return 1

    async def run_op(self, **caps):
        return await self.sut.retry_initial_begin(
            self.operation, window=self.window, sleep=self.clock.sleep, **caps
        )

    async def test_62_seconds_contention_yields_and_then_commits_once(self):
        holder = self.locked()
        released = False
        beats = []

        def release():
            nonlocal released
            self.assertEqual(self.db.events[-2:], ["rollback", "close"])
            if self.clock.seconds >= 62 and not released:
                holder.rollback()
                holder.close()
                released = True

        self.clock.on_sleep = release

        async def heartbeat():
            for _ in range(30):
                beats.append(self.clock.seconds)
                await asyncio.sleep(0)

        beat = asyncio.create_task(heartbeat())
        try:
            result = await self.run_op()
        finally:
            if not released:
                holder.rollback()
                holder.close()
            await beat
        self.assertEqual(result, 1)
        self.assertEqual(self.db.values(), [1])
        self.assertGreater(len(self.calls), 1)
        self.assertGreaterEqual(self.clock.seconds, 62)
        self.assertLess(self.clock.seconds, 300)
        self.assertGreater(len(set(beats)), 1)

    async def test_later_rule_cannot_reset_shared_300_window(self):
        holder = self.locked()
        self.clock.seconds = self.clock.mono = 260
        try:
            with self.assertRaises(self.sut.StorageRetryDeadline):
                await self.run_op()
        finally:
            holder.rollback()
            holder.close()
        self.assertLessEqual(self.clock.seconds, 300)
        self.assertEqual(self.db.values(), [])

    async def test_original_claim_lease_caps_complete_retry(self):
        holder = self.locked()
        self.clock.seconds = self.clock.mono = 62
        try:
            with self.assertRaises(self.sut.StorageRetryDeadline):
                await self.run_op(lease_expires_at=self.clock.start + timedelta(seconds=67))
        finally:
            holder.rollback()
            holder.close()
        self.assertLessEqual(self.clock.seconds, 67)
        self.assertEqual(self.db.values(), [])

    async def test_clock_regression_across_operations_rejected(self):
        self.clock.seconds = self.clock.mono = 200
        self.window.read()
        self.clock.seconds = 199
        with self.assertRaises(self.sut.StorageRetryClockInvalid):
            await self.run_op()
        self.assertEqual(self.calls, [])

    async def test_frozen_wall_cannot_shift_monotonic_collection_deadline(self):
        self.clock.mono = 301
        with self.assertRaises(self.sut.StorageRetryDeadline):
            await self.run_op()
        self.assertEqual(self.calls, [])

    async def test_successful_begin_then_deadline_crosses_before_business(self):
        checkpoints = 0

        def checkpoint():
            nonlocal checkpoints
            checkpoints += 1
            if checkpoints == 2:
                self.clock.seconds = self.clock.mono = 300
            return self.window.operation().checkpoint()

        with self.assertRaises(self.sut.StorageRetryDeadline):
            self.operation(checkpoint)
        self.assertEqual(self.db.values(), [])
        self.assertEqual(self.db.events[-2:], ["rollback", "close"])

    async def test_cancel_after_rollback_close_has_no_background_task(self):
        holder = self.locked()
        waiting = asyncio.Event()

        async def sleep(_):
            self.assertEqual(self.db.events[-2:], ["rollback", "close"])
            waiting.set()
            await asyncio.Event().wait()

        task = asyncio.create_task(
            self.sut.retry_initial_begin(self.operation, window=self.window, sleep=sleep)
        )
        try:
            await waiting.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        finally:
            holder.rollback()
            holder.close()
        self.assertTrue(task.done())
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.db.values(), [])

    async def test_cleanup_failure_is_not_typed_and_not_retried(self):
        for option in ("fail_close", "fail_rollback"):
            holder = self.locked()
            setattr(self.db, option, True)
            before = len(self.calls)
            try:
                with self.assertRaises(RuntimeError) as result:
                    await self.run_op()
                self.assertNotIsInstance(result.exception, self.sut.InitialBusy)
            finally:
                setattr(self.db, option, False)
                holder.rollback()
                holder.close()
            self.assertEqual(len(self.calls) - before, 1)

    async def test_restore_failure_cannot_preserve_typed_busy(self):
        holder = self.locked()
        try:
            with patch.object(
                self.sut, "_restore_timeout", side_effect=self.sut.StorageRetryGuard("restore_fail")
            ):
                with self.assertRaises(self.sut.StorageRetryGuard):
                    await self.run_op()
        finally:
            holder.rollback()
            holder.close()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.clock.delays, [])

    async def test_non_initial_busy_and_snapshot_never_retried(self):
        for statement, code in [
            ("COMMIT", sqlite3.SQLITE_BUSY),
            ("UPDATE items", sqlite3.SQLITE_BUSY),
            ("BEGIN IMMEDIATE", sqlite3.SQLITE_BUSY_SNAPSHOT),
        ]:
            error = sqlite3.OperationalError("synthetic_busy")
            error.sqlite_errorcode = code
            wrapped = OperationalError(statement, None, error)
            calls = []

            def operation(_, calls=calls, wrapped=wrapped):
                calls.append(1)
                raise wrapped

            with self.assertRaises(OperationalError) as result:
                await self.sut.retry_initial_begin(
                    operation, window=self.window, sleep=self.clock.sleep
                )
            self.assertIs(result.exception, wrapped)
            self.assertEqual(calls, [1])

    async def test_nested_or_preused_session_cannot_mint_typed_busy(self):
        with self.db.session() as session:
            session.execute(text("SELECT 1"))
            with self.assertRaises(self.sut.StorageRetryGuard):
                self.sut.fresh_initial_begin_probe(session, checkpoint=lambda: None)

    async def test_long_frozen_fakeclock_finite_unknown(self):
        holder = self.locked()

        async def frozen(_):
            await asyncio.sleep(0)

        try:
            with self.assertRaises(self.sut.StorageRetryClockInvalid):
                await self.sut.retry_initial_begin(self.operation, window=self.window, sleep=frozen)
        finally:
            holder.rollback()
            holder.close()
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.db.values(), [])

    async def test_forward_utc_jump_then_frozen_wall_cannot_extend_lease(self):
        holder = self.locked()
        self.clock.seconds = 200
        self.clock.mono = 100

        async def frozen_wall(seconds):
            self.clock.mono += seconds
            await asyncio.sleep(0)

        try:
            with self.assertRaises(self.sut.StorageRetryDeadline):
                await self.sut.retry_initial_begin(
                    self.operation,
                    window=self.window,
                    sleep=frozen_wall,
                    lease_expires_at=self.clock.start + timedelta(seconds=290),
                )
        finally:
            holder.rollback()
            holder.close()
        self.assertLessEqual(self.clock.mono, 190)
        self.assertEqual(self.db.values(), [])

    async def test_real_restore_denied_or_ignored_invalidates_without_retry(self):
        for result in (sqlite3.SQLITE_DENY, sqlite3.SQLITE_IGNORE):
            holder = self.locked()
            invalidations = []
            before = len(self.calls)

            def authorize(action, first, second, _database, _source, probe_result=result):
                return (
                    probe_result
                    if action == sqlite3.SQLITE_PRAGMA
                    and first == "busy_timeout"
                    and second == "5000"
                    else sqlite3.SQLITE_OK
                )

            def checkout(native, _record, _proxy):
                native.set_authorizer(authorize)

            def invalidated(*_, records=invalidations):
                records.append(True)

            event.listen(self.db.engine, "checkout", checkout)
            event.listen(self.db.engine, "invalidate", invalidated)
            try:
                with self.assertRaises(self.sut.StorageRetryGuard):
                    await self.run_op()
            finally:
                event.remove(self.db.engine, "checkout", checkout)
                event.remove(self.db.engine, "invalidate", invalidated)
                holder.rollback()
                holder.close()
            self.assertTrue(invalidations)
            self.assertEqual(len(self.calls) - before, 1)

    async def test_snapshot_failure_inside_probe_is_not_retried(self):
        native = sqlite3.OperationalError("synthetic_snapshot")
        native.sqlite_errorcode = sqlite3.SQLITE_BUSY_SNAPSHOT

        def fail(_conn, _cursor, statement, _params, _context, _many):
            if statement == "BEGIN IMMEDIATE":
                raise OperationalError(statement, None, native)

        event.listen(self.db.engine, "before_cursor_execute", fail)
        try:
            with self.assertRaises(OperationalError):
                await self.run_op()
        finally:
            event.remove(self.db.engine, "before_cursor_execute", fail)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.clock.delays, [])

    async def test_commit_busy_after_real_body_is_not_retried(self):
        native = sqlite3.OperationalError("synthetic_commit_busy")
        native.sqlite_errorcode = sqlite3.SQLITE_BUSY

        def fail(_connection):
            raise OperationalError("COMMIT", None, native)

        event.listen(self.db.engine, "commit", fail)
        try:
            with self.assertRaises(OperationalError):
                await self.run_op()
        finally:
            event.remove(self.db.engine, "commit", fail)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.clock.delays, [])


if __name__ == "__main__":
    unittest.main()
