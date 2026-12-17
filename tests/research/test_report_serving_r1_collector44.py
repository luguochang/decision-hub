"""Uninstalled R1 native-material controls; no real publication qualification.

Actual SQLite storage, two physical connections, ordinary SQLAlchemy reads and
the existing publication-role ORM/selection query shape are exercised. These
controls do not run Graph, Provider, Host, HTTP or trusted-original replay.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from packages.kernel.decision_hub_kernel.persistence.db import RunRoleOutputRecord
from tools.ops.report_serving_r1.collector import (
    CaptureRejected, Limits, NativeCollector, SourceFile, canonical, cell, parse_select,
)


BOUNDS = Limits(32, 64, 2 * 1024 * 1024, 4096, 8192)


@pytest.fixture
def physical(tmp_path):
    path = tmp_path / "private-control.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE native_rows (id INTEGER PRIMARY KEY, scope TEXT, "
                       "value BLOB, original_clock TEXT, lease_owner TEXT)")
    connection.executemany("INSERT INTO native_rows VALUES (?,?,?,?,?)", [
        (index, "原发布", value, "2026-10-09 20:23:07.490166", "saved-owner")
        for index, value in enumerate([None, 1, 1.0, "1", b"\x00\xff"], 1)
    ])
    connection.commit()
    connection.close()
    writable = create_engine("sqlite+pysqlite:///" + path.as_posix())
    RunRoleOutputRecord.__table__.create(writable)
    with writable.begin() as scope:
        scope.execute(RunRoleOutputRecord.__table__.insert(), [{
            "output_id": "out-publication", "run_id": "run-original",
            "role": "research_publication_source", "schema_version": "publication-control.v4",
            "payload_json": '{ "unknown": null, "failed": true, "counter": "反方" }',
            "payload_hash": "a" * 64, "created_at": datetime(2026, 10, 9, 20, 23, tzinfo=UTC),
        }])
    writable.dispose()
    engine = create_engine("sqlite+pysqlite://", poolclass=NullPool,
                           creator=lambda: sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))
    with Session(engine) as session:
        session.connection().exec_driver_sql("PRAGMA query_only=ON")
        session.connection().exec_driver_sql("BEGIN")
        yield path, engine, session
        session.rollback()
    engine.dispose()


def capture(session, limits=BOUNDS):
    return NativeCollector(session, limits=limits, trace_slot_owned=True)


def reasons(collector):
    return {item["reason_code"] for item in collector.snapshot()["unresolved"]}


def test_native_types_full_columns_and_unmasked_terminal_fields(physical):
    _, _, session = physical
    with capture(session) as collector:
        projected = session.connection().exec_driver_sql(
            "SELECT id FROM native_rows WHERE scope = ? ORDER BY id", ("原发布",)
        ).all()
    saved = collector.snapshot()
    assert len(projected) == len(saved["rows"]) == 5
    kinds = [row["cells"][2]["kind"] for row in saved["rows"]]
    assert kinds == ["null", "integer", "real", "text", "blob"]
    assert all(row["cells"][3]["value"] == "2026-10-09 20:23:07.490166" for row in saved["rows"])
    assert all(row["cells"][4]["value"] == "saved-owner" for row in saved["rows"])
    assert saved["observed_queries_status"] == "complete" and saved["native_changes"] == 0
    assert saved["trusted_original_replay_status"] == "UNKNOWN"
    assert saved["serving_authority"] is False and saved["real_publication_checked"] is False


def test_limit_keeps_complete_predicate_and_zero_member_semantics(physical):
    _, _, session = physical
    with capture(session) as collector:
        assert len(session.connection().exec_driver_sql(
            "SELECT scope FROM native_rows WHERE scope = ? ORDER BY id LIMIT ? OFFSET ?",
            ("原发布", 1, 2)).all()) == 1
        assert not session.connection().exec_driver_sql(
            "SELECT id FROM native_rows WHERE scope = ?", ("missing-reviewer",)).all()
    queries = collector.snapshot()["queries"]
    assert queries[0]["result"]["row_count"] == 1
    assert queries[0]["range_result"]["row_count"] == 5
    assert len(queries[0]["range_typed_parameters"]) == 1
    assert queries[1]["empty_range"] is True and queries[1]["member_identities"] == []
    assert queries[1]["typed_parameters"][0]["cell"] == cell("missing-reviewer").json()


def test_actual_publication_role_orm_and_retained_scalar_shape(physical):
    _, _, session = physical
    table = RunRoleOutputRecord.__table__
    with capture(session) as collector:
        original = session.scalars(select(RunRoleOutputRecord).where(
            RunRoleOutputRecord.run_id == "run-original",
            RunRoleOutputRecord.role == "research_publication_source",
        ).execution_options(populate_existing=True)).one()
        # Same scalar projection shape as retained original-recipe registration.
        assert session.execute(select(table.c.schema_version, table.c.payload_json,
                                      table.c.payload_hash).where(
            table.c.run_id == "run-original", table.c.role == "graph_recipe_selection",
        )).mappings().all() == []
    saved = collector.snapshot()
    assert saved["observed_queries_status"] == "complete"
    assert len(saved["rows"]) == 1 and len(saved["schemas"]) == 1
    columns = saved["rows"][0]["columns"]
    assert saved["rows"][0]["cells"][columns.index("payload_json")]["value"] == original.payload_json
    assert saved["queries"][1]["empty_range"] is True


@pytest.mark.parametrize("sql,code", [
    ("SELECT COUNT(*) FROM native_rows WHERE scope = ?", "r1_function_or_expression_unsupported"),
    ("SELECT a.id FROM native_rows a JOIN native_rows b ON a.id=b.id WHERE a.scope = ?",
     "r1_relational_shape_unsupported"),
    ("SELECT id FROM native_rows WHERE id IN (SELECT id FROM native_rows WHERE scope = ?)",
     "r1_subquery_unsupported"),
    ("SELECT random() FROM native_rows WHERE scope = ?", "r1_function_or_expression_unsupported"),
    ("SELECT id FROM native_rows", "r1_single_table_bounded_where_required"),
])
def test_unresolved_shapes_prevent_observed_complete(physical, sql, code):
    _, _, session = physical
    with capture(session) as collector:
        session.connection().exec_driver_sql(sql, ("原发布",) if "?" in sql else ()).all()
    assert collector.snapshot()["observed_queries_status"] == "incomplete"
    assert code in reasons(collector)


def test_native_bypass_is_visible_and_refused(physical):
    _, _, session = physical
    with capture(session) as collector:
        assert collector.native.execute("SELECT id FROM native_rows WHERE id=1").fetchone() == (1,)
    assert "r1_direct_native_select_unresolved" in reasons(collector)


def test_cross_physical_sqlalchemy_connection_rejected(physical):
    _, engine, session = physical
    with capture(session) as collector:
        with engine.connect() as other, pytest.raises(CaptureRejected, match="cross_connection"):
            other.exec_driver_sql("SELECT id FROM native_rows WHERE id=1")
    assert "r1_cross_connection_query" in reasons(collector)


def test_native_commit_begin_cannot_hide_boundary_cut(physical):
    _, _, session = physical
    with pytest.raises(CaptureRejected, match="snapshot_marker"):
        with capture(session) as collector:
            collector.native.execute("COMMIT")
            collector.native.execute("BEGIN")
    assert "r1_snapshot_marker_or_boundary_changed" in reasons(collector)
    assert collector.snapshot()["observed_queries_status"] == "incomplete"


def test_attempted_write_is_rejected_before_business_sql(physical):
    _, _, session = physical
    with capture(session) as collector:
        with pytest.raises(CaptureRejected, match="nonselect"):
            session.connection().exec_driver_sql("DELETE FROM native_rows WHERE id=1")
    assert collector.snapshot()["native_changes"] == 0
    assert "r1_nonselect_or_executemany" in reasons(collector)


def test_range_size_excess_cannot_yield_partial_complete(physical):
    _, _, session = physical
    bounds = Limits(32, 2, 2 * 1024 * 1024, 4096, 8192)
    with capture(session, bounds) as collector:
        session.connection().exec_driver_sql("SELECT id FROM native_rows WHERE scope=?", ("原发布",)).all()
    assert collector.snapshot()["observed_queries_status"] == "incomplete"
    assert "r1_query_row_limit" in reasons(collector)


def test_source_closure_exact_bytes_and_exit_drift(physical, tmp_path):
    _, _, session = physical
    root = tmp_path / "closure"
    root.mkdir()
    raw = b' {"unknown":null,"reverse":true}\n'
    path = root / "original.json"
    path.write_bytes(raw)
    spec = SourceFile("original.json", hashlib.sha256(raw).hexdigest())
    with capture(session) as collector:
        collector.collect_sources(root, [spec])
    assert collector.snapshot()["sources"][0]["sha256"] == spec.expected_sha256
    assert collector.snapshot()["source_bytes"] == len(raw)
    with pytest.raises(CaptureRejected, match="snapshot_marker"):
        with capture(session) as changed:
            changed.collect_sources(root, [spec])
            path.write_bytes(raw + b"changed")
    assert changed.snapshot()["observed_queries_status"] == "incomplete"


def test_literals_parameter_types_and_alias_cast_have_no_loss(physical):
    _, _, session = physical
    assert parse_select('SELECT CAST(a.original_clock AS VARCHAR) FROM "native_rows" AS a '
                        'WHERE (a.scope=? OR a.scope=\'FROM WHERE JOIN\') ORDER BY a.id').table == "native_rows"
    with capture(session) as collector:
        for value in (1, 1.0, "1", b"1", None):
            session.connection().exec_driver_sql("SELECT id FROM native_rows WHERE value IS ?", (value,)).all()
    parameters = [item["typed_parameters"][0]["cell"]["kind"] for item in collector.snapshot()["queries"]]
    assert parameters == ["integer", "real", "text", "blob", "null"]
    encoded = canonical(collector.snapshot())
    assert json.loads(encoded)["native_changes"] == 0


def test_source_escape_and_hidden_trace_slot_refused(physical, tmp_path):
    _, _, session = physical
    with pytest.raises(CaptureRejected, match="trace_slot"):
        NativeCollector(session, limits=BOUNDS, trace_slot_owned=False)
    with capture(session) as collector:
        with pytest.raises(CaptureRejected, match="source_reference"):
            collector.collect_sources(tmp_path, [SourceFile("../escape", "a" * 64)])
