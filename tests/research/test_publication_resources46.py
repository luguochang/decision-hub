"""Private authority/adapter primitives; not actual full consumer proof."""
import base64
from contextlib import closing
from dataclasses import replace
import sqlite3
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from packages.kernel.decision_hub_kernel.application.research_publication_resources import (
    AuthenticatedResourceClosure, FrozenResource, OriginalPublicationResourceAuthority,
    ResourceBounds, sha,
)
from packages.kernel.decision_hub_kernel.application.research_publication_resource_scope import (
    frozen_data_bytes, frozen_resource_read_scope, frozen_resource_scope_active,
    consume_registered_frozen_resources,
)
from packages.kernel.decision_hub_kernel.application import research_graph_history_versions as history
from packages.kernel.decision_hub_kernel.persistence.publication_dependency_native import Limits, NativeCollector


@pytest.fixture
def copies():
    issuer = OriginalPublicationResourceAuthority(trusted_root=history._CURRENT_ROOT,
        bounds=ResourceBounds(16, 1000, 3000))
    data, code = b'{"exact":"old"}', b"# installed code attestation\n"
    entries = (
        FrozenResource("current-root", "resource.json", "resource.json", sha(data), len(data), "data_resource"),
        FrozenResource("selected-installation", "resource.json", "selected/resource.json", sha(data), len(data), "data_resource"),
        FrozenResource("current-root", "source.py", "source.py", sha(code), len(code), "source_attestation"),
    )
    closure = AuthenticatedResourceClosure("private-authority-seam", str(history._CURRENT_ROOT),
        "private-run", "receipt.json", "a"*64, "registry.json", "b"*64,
        "c"*64, "d"*64, entries, "e"*64)
    # Exact explicit primitive seam: no real receipt/Root/SQL resolver is
    # stubbed or called. This cannot prove normal-runtime source authority.
    issuer._issued[closure.nonce] = closure
    captured = [{"relative_ref": entry.physical_ref, "sha256": entry.sha256,
        "bytes": entry.bytes, "base64": base64.b64encode(code if entry.logical_ref.endswith('.py') else data).decode()}
        for entry in entries]
    return issuer, closure, captured


def test_exact_set_required_no_subset_or_unregistered_source(copies):
    issuer, closure, captured = copies
    for source_set in (captured[:-1], [*captured, captured[0]],
            [{**captured[0], "relative_ref": "unexpected.json"}, *captured[1:]]):
        with pytest.raises(ValueError, match="captured_set_changed"):
            issuer.authorize_frozen(closure, source_set)
    with pytest.raises(ValueError, match="issuer_identity_changed"):
        issuer.authorize_frozen(replace(closure), captured)


def test_whole_frozen_resource_bytes_and_original_types_are_authenticated(copies):
    issuer, closure, captured = copies
    for changed in ({**captured[0], "bytes": str(captured[0]["bytes"])},
                    {**captured[0], "base64": base64.b64encode(b"x"*captured[0]["bytes"]).decode()}):
        with pytest.raises(ValueError, match="captured_(?:identity|bytes)_changed"):
            issuer.authorize_frozen(closure, [changed, *captured[1:]])


def test_data_reader_uses_only_authenticated_copies_and_never_exports_code(copies):
    issuer, closure, captured = copies
    reader = issuer.authorize_frozen(closure, captured)
    # None of these logical resource files exist at physical Root. Positive
    # reads therefore cannot be live-filesystem fallback.
    assert reader.read_data("current-root", "resource.json") == b'{"exact":"old"}'
    assert reader.read_data("selected-installation", "resource.json") == b'{"exact":"old"}'
    assert reader.attest_source("current-root", "source.py") == (captured[2]["sha256"], captured[2]["bytes"])
    for namespace, ref in (("current-root", "missing.json"), ("latest", "resource.json")):
        with pytest.raises(ValueError, match="resource_missing"):
            reader.read_data(namespace, ref)
    with pytest.raises(ValueError, match="code_as_data_forbidden"):
        reader.read_data("current-root", "source.py")


@pytest.fixture
def private_session(tmp_path):
    path = tmp_path / "resource-scope-private.sqlite3"
    with closing(sqlite3.connect(path)) as native, native:
        native.execute("CREATE TABLE samples (id INTEGER PRIMARY KEY)")
        native.execute("INSERT INTO samples VALUES (1)")
    engine = create_engine("sqlite+pysqlite://", poolclass=NullPool,
        creator=lambda: sqlite3.connect(path.as_uri()+"?mode=ro", uri=True))
    try:
        with Session(engine) as session:
            session.connection().exec_driver_sql("PRAGMA query_only=ON")
            session.connection().exec_driver_sql("BEGIN")
            yield session
            session.rollback()
    finally:
        engine.dispose()


def test_scoped_resource_path_keeps_native_collector_and_no_live_resource_IO(copies, private_session):
    issuer, closure, captured = copies
    reader = issuer.authorize_frozen(closure, captured)
    limits = Limits(10, 10, 10000, 10000, 10000)
    with NativeCollector(private_session, limits=limits, trace_slot_owned=True) as collector:
        with frozen_resource_read_scope(private_session, reader):
            assert frozen_resource_scope_active()
            assert frozen_data_bytes("current-root", "resource.json") == b'{"exact":"old"}'
            assert private_session.connection().exec_driver_sql("SELECT id FROM samples WHERE id=?", (1,)).scalar_one() == 1
    assert collector.snapshot()["observed_queries_status"] == "complete"
    assert not frozen_resource_scope_active()
    with pytest.raises(ValueError, match="scope_required"):
        frozen_data_bytes("current-root", "resource.json")


def test_scope_detects_native_commit_begin_and_resets_context(copies, private_session):
    issuer, closure, captured = copies
    reader = issuer.authorize_frozen(closure, captured)
    native = private_session.connection().connection.driver_connection
    with pytest.raises(sqlite3.Error, match="savepoint"):
        with frozen_resource_read_scope(private_session, reader):
            native.execute("COMMIT")
            native.execute("BEGIN")
    assert not frozen_resource_scope_active()


def test_real_registered_consumer_without_resource_seam_cannot_issue_frozen_read(copies, private_session):
    from datetime import datetime, timezone
    issuer, closure, captured = copies
    reader = issuer.authorize_frozen(closure, captured)
    with pytest.raises(ValueError, match="registered_frozen_resource_seam_unavailable"):
        consume_registered_frozen_resources(private_session, "private-run", as_of=datetime.now(timezone.utc),
            resources=reader, consume=lambda quality, mapped: quality)


def test_queryonly_assignment_is_still_native_unresolved(copies, private_session):
    limits = Limits(10, 10, 10000, 10000, 10000)
    with NativeCollector(private_session, limits=limits, trace_slot_owned=True) as collector:
        collector.native.execute("PRAGMA query_only=OFF")
        collector.native.execute("PRAGMA query_only=ON")
    assert collector.snapshot()["observed_queries_status"] == "incomplete"
