"""One current registered original quality read. SQL census, NOT R1 closure.

Root reviews/pins this file and supplies an exact already-guarded current
release receipt. The child alone opens one physical query-only RO snapshot;
the supervisor kills it after 90 seconds. No HTTP/model/startup/DDL/rows export.
Private JSONL contains full SQL/typed bindings and must never be raw-printed.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone

BUDGET_SECONDS = 90
MAX_ACTUAL_SELECTS = 4000
MAX_SQL_BYTES = 16 * 1024 * 1024


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def typed(value):
    kind = type(value)
    if value is None:
        result = {"kind": "null", "value": None}
    elif kind is int:
        result = {"kind": "integer", "value": str(value)}
    elif kind is float and math.isfinite(value):
        result = {"kind": "real", "value": value.hex()}
    elif kind is str:
        result = {"kind": "text", "value": value,
                  "utf8_sha256": digest(value.encode("utf-8"))}
    elif kind is bytes:
        result = {"kind": "blob", "value": base64.b64encode(value).decode("ascii")}
    else:
        raise ValueError("census_native_parameter_type_unsupported")
    return {"python_type": kind.__name__, "cell": result}


def safe_absolute(path: Path, *, must_exist=True) -> Path:
    path = path.absolute()
    if ".." in path.parts:
        raise ValueError("census_path_escape")
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        try:
            stat = current.lstat()
        except FileNotFoundError:
            if must_exist:
                raise
            continue
        if current.is_symlink() or getattr(stat, "st_file_attributes", 0) & 0x400:
            raise ValueError("census_path_link_forbidden")
    return path


def save(path, value):
    raw = canonical(value)
    with path.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return {"sha256": digest(raw), "bytes": len(raw)}


def arguments():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--receipt-sha256", required=True)
    parser.add_argument("--script-sha256", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--expected-report-sha256", required=True)
    parser.add_argument("--expected-decision-sha256", required=True)
    parser.add_argument("--expected-registration-count", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--_child", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args()


def worker(args):
    started = time.monotonic()
    root = safe_absolute(args.root)
    output = safe_absolute(args.output)
    receipt_path = safe_absolute(args.receipt)
    receipt_ref = receipt_path.relative_to(root).as_posix()
    database = safe_absolute(args.database)
    # Only ROOT product packages. Never import apps.hub_api.main/create_app.
    sys.path.insert(0, str(root))
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import NullPool
    from packages.kernel.decision_hub_kernel.application import research_graph_history_versions as history
    from packages.kernel.decision_hub_kernel.application import research_graph_recipe_v3 as recipe
    from packages.kernel.decision_hub_kernel.application import research_quality_view as quality
    from packages.kernel.decision_hub_kernel.application.product_release_provenance import resolve_product_receipt
    from packages.kernel.decision_hub_kernel.application.research_graph_binding import _ReadSourceGuard

    def loaded_root_files():
        values = {}
        for name, module in tuple(sys.modules.items()):
            if name == "packages" or name.startswith("packages."):
                raw_path = getattr(module, "__file__", None)
                if raw_path is not None:
                    path = safe_absolute(Path(raw_path))
                    relative = path.relative_to(root).as_posix()  # DEV/other product rejects.
                    values[relative] = digest(path.read_bytes())
        return values

    loaded_before = loaded_root_files()
    receipt_raw = history._managed_read(receipt_ref)
    if digest(receipt_raw) != args.receipt_sha256:
        raise ValueError("census_current_receipt_changed")
    resolved = resolve_product_receipt(receipt_raw, expected_root=root,
        read_resource=history._managed_read, expected_sha256=args.receipt_sha256)
    history.configure_retained_recipe_registry_from_validated_release(
        receipt_path=receipt_path, receipt_sha256=args.receipt_sha256)
    recipe.configure_graph_recipe_v3_from_validated_release(
        receipt_path=receipt_path, receipt_sha256=args.receipt_sha256)
    registry_ref = resolved.value["evidence"]["retained_recipe_archives_v1"]["registry"]
    registry_raw = history._managed_read(registry_ref["path"])
    if digest(registry_raw) != registry_ref["sha256"]:
        raise ValueError("census_current_registry_changed")
    if len(json.loads(registry_raw)["registrations"]) != args.expected_registration_count:
        raise ValueError("census_current_registry_count_changed")
    pins = {receipt_ref: args.receipt_sha256, registry_ref["path"]: registry_ref["sha256"],
            **dict(resolved.transport), **loaded_before}
    manifest = recipe.graph_recipe_manifest_v3()
    pins.update({v.path: v.payload_hash for v in (*manifest.source_files, *manifest.schema_files)})
    pins[manifest.registration.path] = manifest.registration.sha256

    def verify_pins():
        for ref, expected in pins.items():
            if digest(history._managed_read(ref)) != expected:
                raise ValueError("census_current_source_pin_changed")

    verify_pins()
    guard = _ReadSourceGuard.capture()
    if guard is None or not guard.matches():
        raise ValueError("census_current_source_guard_unavailable")
    owner = quality.read_published_research_quality_in_session
    owner_code = owner.__code__
    prepared_ms = (time.monotonic() - started) * 1000
    print(json.dumps({"phase": "normal_registered_reader_ready", "registration_count":
        args.expected_registration_count, "source_pin_count": len(pins),
        "receipt_sha256": args.receipt_sha256}), flush=True)
    sql_path = output / "sql-private.jsonl"
    count = 0
    sql_bytes = 0
    families = {}
    native_distinct = set()
    violations = []
    engine = create_engine("sqlite+pysqlite://", poolclass=NullPool,
        creator=lambda: sqlite3.connect(database.as_uri() + "?mode=ro", uri=True))
    try:
        with sql_path.open("xb") as inventory, Session(engine) as session:
            connection = session.connection()
            connection.exec_driver_sql("PRAGMA query_only=ON")
            connection.exec_driver_sql("BEGIN")
            native = connection.connection.driver_connection
            if not isinstance(native, sqlite3.Connection) or not native.in_transaction:
                raise ValueError("census_physical_snapshot_required")
            changes = native.total_changes

            def record(value):
                nonlocal sql_bytes
                raw = canonical(value) + b"\n"
                if sql_bytes + len(raw) > MAX_SQL_BYTES:
                    violations.append("census_sql_inventory_bound")
                    native.interrupt()
                    raise ValueError(violations[-1])
                inventory.write(raw)
                inventory.flush()
                sql_bytes += len(raw)

            def native_trace(statement):
                nonlocal count
                # Trace has expanded SQL, not typed bindings. ORM originals
                # remain separately preserved below; no SELECT rows fetched.
                if re.match(r"\s*(?:SELECT|WITH|EXPLAIN)\b", statement, re.I):
                    count += 1
                    if count > MAX_ACTUAL_SELECTS:
                        violations.append("census_actual_query_bound")
                        native.interrupt()
                        return
                    key = digest(statement.encode("utf-8"))
                    if key not in native_distinct:
                        native_distinct.add(key)
                        record({"kind": "native_expanded", "statement": statement,
                                "statement_sha256": key, "first_actual_ordinal": count})
                elif re.match(r"\s*(?:INSERT|UPDATE|DELETE|REPLACE|CREATE|DROP|ALTER|ATTACH|DETACH|VACUUM)\b", statement, re.I):
                    violations.append("census_unexpected_write_or_attach")
                    native.interrupt()

            def before(actual, cursor, statement, parameters, context, many):
                if actual is not connection or many or violations:
                    raise ValueError("census_physical_connection_or_budget_changed")
                if isinstance(parameters, dict):
                    bound = {key: typed(value) for key, value in sorted(parameters.items())}
                elif isinstance(parameters, (tuple, list)):
                    bound = [typed(value) for value in parameters]
                else:
                    raise ValueError("census_native_binding_shape_unsupported")
                query_id = digest(canonical([statement, bound]))
                shape = digest(statement.encode("utf-8"))
                families[shape] = families.get(shape, 0) + 1
                record({"kind": "sqlalchemy_native", "query_id": query_id,
                        "shape_sha256": shape, "statement": statement,
                        "typed_parameters": bound})

            native.set_trace_callback(native_trace)
            native.set_progress_handler(lambda: bool(violations), 1000)
            event.listen(connection, "before_cursor_execute", before)
            read_start = time.monotonic()
            try:
                # EXACTLY ONE registered real consumer, no fixture aliases.
                view = owner(session, args.run_id, as_of=datetime.now(timezone.utc))
                if (violations or native.total_changes != changes or not native.in_transaction
                        or native.execute("PRAGMA query_only").fetchone() != (1,)):
                    raise ValueError("census_native_snapshot_or_budget_changed")
            finally:
                event.remove(connection, "before_cursor_execute", before)
                native.set_trace_callback(None)
                native.set_progress_handler(None, 0)
                session.rollback()
            read_ms = (time.monotonic() - read_start) * 1000
            if (view.status != "available" or view.decision is None
                    or view.run_id != args.run_id
                    or digest(view.decision.full_report_json.encode("utf-8")) != args.expected_report_sha256
                    or view.decision.full_report_hash != args.expected_report_sha256
                    or view.decision.decision_hash != args.expected_decision_sha256):
                raise ValueError("census_original_report_or_decision_changed")
            inventory.flush()
            os.fsync(inventory.fileno())
    finally:
        engine.dispose()
    if owner is not quality.read_published_research_quality_in_session or owner.__code__ is not owner_code:
        raise ValueError("census_registered_consumer_changed")
    if not guard.matches():
        raise ValueError("census_current_source_guard_changed")
    verify_pins()
    loaded_after = loaded_root_files()
    if any(loaded_after.get(ref) != value for ref, value in loaded_before.items()):
        raise ValueError("census_loaded_root_module_changed")
    quality_file = output / "quality-private.json"
    with quality_file.open("xb") as stream:
        stream.write(view.model_dump_json().encode("utf-8"))
    result = {"schema_version": "publication-quality-sql-census.v1", "status": "complete_shapes_only",
        "actual_select_count": count, "sqlalchemy_query_count": sum(families.values()),
        "shape_count": len(families), "shape_counts": families,
        "native_distinct_count": len(native_distinct), "sql_bytes": sql_bytes,
        "sql_sha256": digest(sql_path.read_bytes()), "quality_bytes": quality_file.stat().st_size,
        "quality_sha256": digest(quality_file.read_bytes()), "report_sha256": args.expected_report_sha256,
        "report_bytes": len(view.decision.full_report_json.encode("utf-8")),
        "decision_sha256": args.expected_decision_sha256, "native_changes": 0,
        "physical_begin": True, "query_only": True, "source_guard_entry_exit": "same",
        "current_receipt_sha256": args.receipt_sha256, "registry": registry_ref,
        "registry_count": args.expected_registration_count,
        "current_source_pins": pins, "loaded_root_files_entry": loaded_before,
        "loaded_root_files_exit": loaded_after, "prepare_ms": prepared_ms, "read_ms": read_ms,
        "total_ms": (time.monotonic() - started) * 1000,
        "original_consume_count": 1, "native_row_export_count": 0,
        "trusted_original_replay_status": "UNKNOWN", "complete_material_closure": "UNKNOWN",
        "serving_authority": False, "financial_qualification": False, "http_le_2s": "UNKNOWN"}
    ref = save(output / "receipt.json", result)
    print(json.dumps({"phase": "census_complete_shapes_only", "actual_select_count": count,
        "shape_count": len(families), "sql_sha256": result["sql_sha256"],
        "receipt_sha256": ref["sha256"], "raw_report_sha256": args.expected_report_sha256}), flush=True)


def main():
    args = arguments()
    for value in (args.receipt_sha256, args.script_sha256,
                  args.expected_report_sha256, args.expected_decision_sha256):
        if not re.fullmatch(r"[a-f0-9]{64}", value):
            raise ValueError("census_explicit_sha_required")
    script = safe_absolute(Path(__file__))
    if digest(script.read_bytes()) != args.script_sha256:
        raise ValueError("census_reviewed_script_changed")
    if args.expected_registration_count < 1:
        raise ValueError("census_expected_registry_count_required")
    if args._child:
        worker(args)
        return
    root = safe_absolute(args.root)
    output = safe_absolute(args.output, must_exist=False)
    relative = output.relative_to(root).as_posix()
    if not relative.startswith("artifacts/market-risk-implementation-20261007/B2/"):
        raise ValueError("census_private_artifact_destination_required")
    output.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    command = [sys.executable, "-X", "utf8", "-B", str(script), *sys.argv[1:], "--_child"]
    log_path = output / "execution-private.log"
    started = time.monotonic()
    with log_path.open("xb") as log:
        child = subprocess.Popen(command, cwd=root, env=env, stdout=log, stderr=log,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            code = child.wait(timeout=BUDGET_SECONDS)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            code = -90
    outcome = {"phase": "complete" if code == 0 else "failed_private_evidence_preserved",
        "exit_code": code, "elapsed_ms": (time.monotonic() - started) * 1000,
        "script_sha256": args.script_sha256,
        "receipt_sha256": args.receipt_sha256, "budget_seconds": BUDGET_SECONDS,
        "max_actual_selects": MAX_ACTUAL_SELECTS, "max_private_sql_bytes": MAX_SQL_BYTES}
    save(output / "supervisor.json", outcome)
    print(json.dumps(outcome), flush=True)
    raise SystemExit(0 if code == 0 else 1)


if __name__ == "__main__":
    main()
