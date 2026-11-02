"""Private SQLite and clock fixtures for positioning storage behavior tests."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker


class Clock:
    def __init__(self):
        self.start = datetime(2026, 11, 1, tzinfo=UTC)
        self.seconds = 0.0
        self.mono = 0.0
        self.on_sleep = lambda: None
        self.delays = []

    def utc(self):
        return self.start + timedelta(seconds=self.seconds)

    def monotonic(self):
        return self.mono

    async def sleep(self, seconds):
        if seconds <= 0:
            raise AssertionError("No busy polling")
        self.delays.append(seconds)
        self.seconds += seconds
        self.mono += seconds
        self.on_sleep()
        await asyncio.sleep(0)


class Database:
    def __init__(self, path):
        self.engine = create_engine("sqlite+pysqlite:///" + path.as_posix())
        event.listen(
            self.engine, "connect", lambda native, _: native.execute("PRAGMA busy_timeout=5000")
        )
        self.factory = sessionmaker(self.engine, expire_on_commit=False)
        self.events = []
        self.fail_close = False
        self.fail_rollback = False
        with self.engine.begin() as conn:
            conn.execute(text("CREATE TABLE items (value INTEGER NOT NULL)"))

    @contextmanager
    def session(self):
        session = self.factory()
        try:
            yield session
            session.commit()
            self.events.append("commit")
        except Exception as error:
            session.rollback()
            self.events.append("rollback")
            if self.fail_rollback:
                raise RuntimeError("synthetic_rollback_failure") from error
            raise
        finally:
            session.close()
            self.events.append("close")
            if self.fail_close:
                raise RuntimeError("synthetic_close_failure")

    def values(self):
        with self.engine.connect() as conn:
            return list(conn.execute(text("SELECT value FROM items")).scalars())
