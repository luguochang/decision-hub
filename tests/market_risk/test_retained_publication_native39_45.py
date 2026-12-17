"""One actual old publication, restored into a new private native SQLite DB.

No live DB/HTTP/DSH execution, rewritten role JSON, or forged success. File IO
aliases the logical archive namespace to Root's already captured physical 39
capsule. Its original manifest builder, old Commit and policy/Artifact readers
remain unmodified; the historical installation receipt keeps its original Root.
The fixture export explicitly does not claim a complete database clone.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from packages.kernel.decision_hub_kernel.application import commit
from packages.kernel.decision_hub_kernel.application import (
    research_graph_history_versions as history,
)
from packages.kernel.decision_hub_kernel.application import research_recipe_archive as capture
from packages.kernel.decision_hub_kernel.application.research_graph_binding import GraphFinalProjectionRef
from packages.kernel.decision_hub_kernel.persistence.db import ResearchResultRecord, RunRecord

ROOT = Path(__file__).resolve().parents[2].parent / "decision-hub"
B2 = ROOT / "artifacts/market-risk-implementation-20261007/B2"
FIXTURE = B2 / "release45/publication-originals39-native-fixture45_01.json"
FIXTURE_SHA = "456fcac681244d7630d3062839af999122015aca6f9c087dd520d9555b21356c"
SUPPLEMENT = B2 / "release45/publication-originals39-native-supplement45_01.json"
SUPPLEMENT_SHA = "01a279f5db04f209b202be5029e6c07fdb3a272ffdbec6f8b03ddcaa3951eeff"
GRAPH = "b154090e3147614e52248002779531f89a46f08d5c542ddb1890948bd2f480c1"
INDEX_SHA = "e5c486c063dbc9b0e0d09fd24b7b3b038eb02da99d25636b79133957a71d951f"
INSTALLATION_SHA = "f8214f963ad9839e4c05b84338a9e8c2d98a683a82424ae926ec778c409a665b"
REPORT_SHA = "f3c1629fd171f4b21e03afcfb6829515325d91cb4c051dfdb1644bff6211c523"
SOURCE = B2 / "release45/capture39-source"
BASE = "packages/kernel/research_recipe_versions/"


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def decode(cell):
    kind, value = cell["type"], cell["value"]
    if kind == "blob":
        return base64.b64decode(value, validate=True)
    if kind == "real":
        return float.fromhex(value)
    assert kind in {"null", "integer", "text"}
    return value


def native_cell(value, kind):
    if kind == "blob":
        value = base64.b64encode(value).decode("ascii")
    elif kind == "real":
        value = value.hex()
    return {"type": kind, "value": value}


def quoted(value):
    return '"' + value.replace('"', '""') + '"'


def restore_native(path, fixture):
    count = 0
    with sqlite3.connect(path) as native:
        assert native.execute("PRAGMA foreign_keys").fetchone() == (0,)
        for table in fixture["tables"]:
            native.execute(table["create_table_sql"])
        for table in fixture["tables"]:
            columns = table["column_order"]
            sql = "INSERT INTO " + quoted(table["name"]) + " (" + ",".join(map(quoted, columns)) + ") VALUES ("
            sql += ",".join("?" for _ in columns) + ")"
            for row in table["rows"]:
                original = json.dumps(row["cells"], ensure_ascii=False, separators=(",", ":"),
                                      allow_nan=False).encode()
                assert sha(original) == row["native_row_sha256"]
                native.execute(sql, tuple(map(decode, row["cells"])))
                count += 1
        # Automatic SQLite indexes are recreated by the original table DDL.
        # Explicit original indexes/triggers are installed after data import.
        for table in fixture["tables"]:
            for item in table["sqlite_master"]:
                if item["type"] in {"index", "trigger"} and item["sql"] is not None:
                    native.execute(item["sql"])
        for table in fixture["tables"]:
            name, columns = table["name"], table["column_order"]
            assert [list(row) for row in native.execute("PRAGMA table_xinfo(" + quoted(name) + ")")] == table["pragma_table_xinfo"]
            for row in table["rows"]:
                keys = table["primary_key"]
                where = " AND ".join(quoted(key) + "=?" for key in keys)
                parameters = tuple(decode(row["cells"][columns.index(key)]) for key in keys)
                selected = ",".join(map(quoted, columns))
                selected += "," + ",".join("typeof(" + quoted(c) + ")" for c in columns)
                actual = native.execute("SELECT " + selected + " FROM " + quoted(name) + " WHERE " + where, parameters).fetchall()
                assert len(actual) == 1
                size = len(columns)
                cells = [native_cell(actual[0][i], actual[0][size + i]) for i in range(size)]
                assert cells == row["cells"]
    assert count == 511


def test_actual39_publication_uses_exact_original_installation_and_native_artifact(
    tmp_path, monkeypatch,
):
    fixture_raw = FIXTURE.read_bytes()
    assert sha(fixture_raw) == FIXTURE_SHA
    fixture = json.loads(fixture_raw)
    assert fixture["schema_version"] == "retained-publication-native-fixture.v1"
    assert fixture["fixture_complete"] is False and fixture["unknown_dependencies"] == []
    assert Path(fixture["source_root"]).resolve() == ROOT.resolve()
    supplement_raw = SUPPLEMENT.read_bytes()
    assert sha(supplement_raw) == SUPPLEMENT_SHA
    supplement = json.loads(supplement_raw)
    assert supplement["base_fixture_sha256"] == FIXTURE_SHA
    assert supplement["fixture_complete"] is False and supplement["unknown_dependencies"] == []
    assert {table["name"] for table in supplement["tables"]} == {
        "observations", "forecasts", "research_usage_snapshots",
    }
    assert sum(len(table["rows"]) for table in fixture["tables"]) == 470
    assert sum(len(table["rows"]) for table in supplement["tables"]) == 41
    fixture = {**fixture, "tables": [*fixture["tables"], *supplement["tables"]]}
    index_raw = capture._read(capture._io_path(SOURCE / BASE / GRAPH / "release.json"))
    assert sha(index_raw) == INDEX_SHA
    index = json.loads(index_raw)
    assert index["installation_binding"]["receipt"] == {
        "path": "artifacts/mr-release-b2b4-39/product-validated-builds.json", "sha256": INSTALLATION_SHA,
    }
    registration = {"directory": GRAPH, "index_hash": INDEX_SHA, "graph_hash": GRAPH,
                    "selector_hash": index["selector_identity"]["implementation_hash"],
                    "private_original_orm": True}
    registry_raw = capture._canonical({"schema_version": "research-retained-recipe-registry.v2",
                                       "registrations": [registration]})
    registry_ref = {"path": BASE + "registries/" + sha(registry_raw) + ".json", "sha256": sha(registry_raw)}
    sources = {BASE + GRAPH + "/release.json": INDEX_SHA, registry_ref["path"]: registry_ref["sha256"]}
    frozen_before = {}
    for name, digest in index["all_files"].items():
        relative = BASE + GRAPH + "/root/" + name if name in index["stored_files"] else name
        path = SOURCE / relative if name in index["stored_files"] else ROOT / name
        raw = capture._read(capture._io_path(path))
        assert sha(raw) == digest
        frozen_before[relative] = raw
        sources[relative] = digest
    # This new process's file-only registry fixture authorizes no build,
    # Factory, active Run, permission renewal or installation write.
    receipt_name = "artifacts/private-runtime45-native39/receipt.json"
    receipt_raw = capture._canonical({
        "schema": "product-validated-builds.v1", "repository_root": str(ROOT), "sources": sources,
        "artifacts": {"private/fixture-only": "1" * 64}, "plugin_build_hash": "2" * 64,
        "evidence": {"retained_recipe_archives_v1": {"registry": registry_ref}},
    })
    virtual = {receipt_name: receipt_raw, registry_ref["path"]: registry_raw}
    original_read = history._managed_read
    stage_relative = SOURCE.relative_to(ROOT).as_posix()

    def read_archive_namespace(relative):
        if relative in virtual:
            return virtual[relative]
        if relative.startswith(BASE + GRAPH + "/"):
            return original_read(stage_relative + "/" + relative)
        return original_read(relative)

    monkeypatch.setattr(history, "_CURRENT_ROOT", ROOT)
    monkeypatch.setattr(history, "_RESOURCE_ROOT", SOURCE / BASE)
    monkeypatch.setattr(history, "_managed_read", read_archive_namespace)
    monkeypatch.setattr(history, "_REGISTRY_BINDING", None)
    monkeypatch.setattr(history, "_LOADED", {})
    history.configure_retained_recipe_registry_from_validated_release(
        receipt_path=ROOT / receipt_name, receipt_sha256=sha(receipt_raw),
    )
    path = tmp_path / "only-private-original39.sqlite3"
    restore_native(path, fixture)
    tables = {table["name"]: table for table in fixture["tables"]}
    role_table = tables["run_role_outputs"]
    roles = [dict(zip(role_table["column_order"], map(decode, row["cells"])))
             for row in role_table["rows"]]
    publication = json.loads(next(row["payload_json"] for row in roles
                                  if row["role"] == "research_publication_source"))
    final = json.loads(next(row["payload_json"] for row in roles if row["role"] == "research_graph_final"))
    declared = commit.ResearchSessionResult.model_validate(final["projected_result"])
    assert sha(history._canonical(declared.model_dump(mode="json")).encode()) == publication["declared_result_hash"]
    reference = GraphFinalProjectionRef.model_validate_json(history._canonical(publication["graph_final_ref"]))
    run_id = fixture["run_id"]
    engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))
    try:
        with Session(engine) as session:
            session.connection().exec_driver_sql("PRAGMA query_only=ON")
            session.connection().exec_driver_sql("BEGIN")
            native = session.connection().connection.driver_connection
            transaction = session.get_transaction()
            run = session.get(RunRecord, run_id)
            result = session.get(ResearchResultRecord, run_id)
            assert sha(result.payload_json.encode()) == result.payload_hash == publication["result_payload_hash"]
            # The user download is a report renderer output, not native Result
            # bytes. Preserve its original independently; HTTP regression is a
            # separate formal release gate, not claimed by this private reader.
            assert sha((B2 / "release39/eth-terminal39_01/report.json").read_bytes()) == REPORT_SHA
            actual = commit._read_publication_source_in_session(
                session, run=run, reference=reference, declared=declared,
                expected_lease_owner=None, candidate=None, gate=None,
            )
            artifact_id, gate = actual
            assert artifact_id == publication["artifact_id"] == run.artifact_id
            assert {"status": gate.status.value, "decisions": gate.decisions} == publication["gate"]
            assert native.in_transaction and native.total_changes == 0
            assert session.get_transaction() is transaction
            assert history._V3_READ_SCOPE.get() is None and history._VERIFIED_RELEASE_READ.get() is None
            private = history._LOADED[GRAPH]
            old_commit = private.load(history._COMMIT)
            assert old_commit is not commit and old_commit.__package__.startswith(private.prefix)
            assert private.registration.directory == GRAPH
    finally:
        engine.dispose()
        for private in history._LOADED.values():
            private.discard()
    assert sha(FIXTURE.read_bytes()) == FIXTURE_SHA
    assert sha(SUPPLEMENT.read_bytes()) == SUPPLEMENT_SHA
    for relative, raw in frozen_before.items():
        path = SOURCE / relative if relative.startswith(BASE) else ROOT / relative
        assert capture._read(capture._io_path(path)) == raw
