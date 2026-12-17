"""Explicit future resource seam; never a process-global Path monkeypatch.

Data helpers use frozen_data_bytes during an authenticated frozen consumer.
Current/old code loading and source guards continue through normal registered
installed code, and cannot request executable source through this data API.
Current product has no registered seam and therefore cannot pass this entry.
"""
from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import sqlite3
import threading
from uuid import uuid4

from sqlalchemy.orm import Session

from . import research_quality_view as registered_original
from .research_publication_resources import FrozenPublicationResourceReader, sha


@dataclass(frozen=True)
class _ResourceScope:
    session: Session
    reader: FrozenPublicationResourceReader
    thread: int
    connection: object
    native: sqlite3.Connection
    transaction: object
    nested: object
    changes: int

    def require(self):
        try:
            valid = (self.thread == threading.get_ident()
                and self.session.connection() is self.connection
                and self.connection.connection.driver_connection is self.native
                and self.session.get_transaction() is self.transaction
                and self.session.get_nested_transaction() is self.nested
                and self.native.in_transaction and self.native.total_changes == self.changes
                and not (self.session.new or self.session.dirty or self.session.deleted)
                and self.native.execute("PRAGMA query_only").fetchone() == (1,))
        except (AttributeError, sqlite3.Error):
            valid = False
        if not valid:
            raise ValueError("publication_frozen_resource_scope_changed")


_ACTIVE: ContextVar[_ResourceScope | None] = ContextVar("publication-frozen-data-resources", default=None)


def frozen_data_bytes(namespace: str, logical_ref: str) -> bytes:
    """Mandatory frozen data read: absent scope is rejection, never live IO."""
    scope = _ACTIVE.get()
    if scope is None:
        raise ValueError("publication_frozen_resource_scope_required")
    scope.require()
    raw = scope.reader.read_data(namespace, logical_ref)
    scope.require()
    return raw


def frozen_resource_scope_active() -> bool:
    scope = _ACTIVE.get()
    if scope is None:
        return False
    scope.require()
    return True


@contextmanager
def frozen_resource_read_scope(session: Session, reader: FrozenPublicationResourceReader
                               ) -> Generator[None, None, None]:
    if _ACTIVE.get() is not None:
        raise ValueError("publication_frozen_resource_nested_scope_forbidden")
    connection = session.connection()
    native = connection.connection.driver_connection
    if not isinstance(native, sqlite3.Connection):
        raise ValueError("publication_frozen_resource_sqlite_required")
    scope = _ResourceScope(session, reader, threading.get_ident(), connection, native,
                           session.get_transaction(), session.get_nested_transaction(), native.total_changes)
    scope.require()
    marker = "frozen_resource_" + uuid4().hex
    native.execute("SAVEPOINT " + marker)
    token = _ACTIVE.set(scope)
    released = False
    try:
        yield
        scope.require()
        # A native COMMIT/BEGIN cannot impersonate the original snapshot.
        native.execute("RELEASE SAVEPOINT " + marker)
        released = True
    finally:
        _ACTIVE.reset(token)
        if not released:
            try:
                native.execute("RELEASE SAVEPOINT " + marker)
            except sqlite3.Error:
                pass


def consume_registered_frozen_resources(session: Session, run_id: str, *,
        as_of: datetime, resources: FrozenPublicationResourceReader, consume: Callable):
    """Normal registered function only; current product rejects at admission.

    Next product seam must call existing full original consumer inside this
    data scope, routing every resource IO through fixed logical namespaces.
    All original SQL/version/installation/permission/sidecar gates still run.
    This admission alone does not certify complete resource consumption.
    """
    if run_id != resources.closure.run_id:
        raise ValueError("publication_frozen_resource_run_changed")
    resources.require_registered_contract(registered_original)
    function = registered_original.consume_frozen_publication_resources_in_session
    code = function.__code__
    code_path = Path(registered_original.__file__).absolute()
    root = Path(resources.closure.repository_root)
    code_ref = code_path.relative_to(root).as_posix()
    expected, size = resources.attest_source("current-root", code_ref)
    actual = code_path.read_bytes()  # Installed trusted source, not bundle code.
    if len(actual) != size or sha(actual) != expected:
        raise ValueError("publication_registered_frozen_reader_source_changed")
    with frozen_resource_read_scope(session, resources):
        result = function(session, run_id, as_of=as_of, consume=consume)
        if (registered_original.consume_frozen_publication_resources_in_session is not function
                or function.__code__ is not code or code_path.read_bytes() != actual):
            raise ValueError("publication_registered_frozen_reader_source_changed")
    return result
