"""One pinned normal quality read: native rows plus declared resources/file census.

Uninstalled diagnostic. This does NOT issue a frozen publication proof, replay
an old consumer, install routes, or grant financial qualification. Root reviews
the exact script and two exact helper files before its one authorized RO run.
Private payloads/SQL/absolute paths must not be printed. No whole DB clone.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time

BUDGET_SECONDS = 90
MAX_ACTUAL_SELECTS = 4000
MAX_ROWS_PER_QUERY = 4000
MAX_NATIVE_BYTES = 192 * 1024 * 1024
MAX_SOURCE_FILE_BYTES = 2 * 1024 * 1024
MAX_SOURCE_BYTES = 64 * 1024 * 1024
MAX_RESOURCES = 2048
MAX_MATERIAL_BYTES = 320 * 1024 * 1024
MAX_FILE_EVENTS = 20000
MAX_FILE_CENSUS_BYTES = 16 * 1024 * 1024


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def safe_absolute(path: Path, *, must_exist=True):
    path = path.absolute()
    if ".." in path.parts:
        raise ValueError("capture_path_escape")
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        try:
            status = current.lstat()
        except FileNotFoundError:
            if must_exist:
                raise
            continue
        if current.is_symlink() or getattr(status, "st_file_attributes", 0) & 0x400:
            raise ValueError("capture_path_link_forbidden")
    return path


def file_sha(path):
    digestor, count = hashlib.sha256(), 0
    with path.open("rb") as stream:
        while chunk := stream.read(65536):
            digestor.update(chunk)
            count += len(chunk)
    return digestor.hexdigest(), count


def save(path, value, *, bound):
    """Streaming canonical encoding; exact bytes, no second giant raw buffer."""
    digestor, count = hashlib.sha256(), 0
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False)
    with path.open("xb") as stream:
        for piece in encoder.iterencode(value):
            raw = piece.encode("utf-8")
            count += len(raw)
            if count > bound:
                raise ValueError("capture_private_file_bound")
            stream.write(raw)
            digestor.update(raw)
        stream.flush()
        os.fsync(stream.fileno())
    result = {"path": path.name, "sha256": digestor.hexdigest(), "bytes": count}
    if file_sha(path) != (result["sha256"], count):
        raise ValueError("capture_private_file_readback_changed")
    return result


def load_pinned(path, expected_sha, name):
    """Only an explicit reviewed helper. Never adds DEV packages to sys.path."""
    path = safe_absolute(path)
    if file_sha(path)[0] != expected_sha or name in sys.modules:
        raise ValueError("capture_helper_pin_or_namespace_changed")
    specification = importlib.util.spec_from_file_location(name, path)
    if specification is None or specification.loader is None:
        raise ValueError("capture_helper_loader_unavailable")
    module = importlib.util.module_from_spec(specification)
    sys.modules[name] = module
    specification.loader.exec_module(module)
    return module


def normalized_path(value):
    """For membership only. Preserve the original audit value separately."""
    text = os.fsdecode(value)
    if text.startswith("\\\\?\\"):
        text = text[4:]
    return os.path.normcase(os.path.abspath(text))


class FileCensus:
    """Python audit open observation, not global FS monkeypatch or full OS proof.

    Unknown data paths remain explicit; they never expand the authorized set.
    Capture-owned writes occur outside the active consumer observation scope.
    """
    def __init__(self, root, closure):
        self.active = False
        self.count = self.byte_count = 0
        self.entries = {}
        self.unknown = set()
        self.declared = {normalized_path(root / item.physical_ref):
            (item.physical_ref, item.purpose, item.sha256) for item in closure.entries}
        self.runtime_roots = tuple(normalized_path(value) for value in
            {sys.prefix, sys.base_prefix})

    def audit(self, event, arguments):
        if not self.active or event != "open":
            return
        self.count += 1
        if self.count > MAX_FILE_EVENTS:
            raise ValueError("capture_file_census_event_bound")
        if len(arguments) != 3:
            raise ValueError("capture_file_audit_shape_unknown")
        raw_path, mode, flags = arguments
        if type(flags) is not int or flags & (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC):
            raise ValueError("capture_consumer_file_write_forbidden")
        if isinstance(raw_path, (str, bytes, os.PathLike)):
            original = os.fsdecode(raw_path)
            absolute = normalized_path(original)
            registered = self.declared.get(absolute)
            if registered is not None:
                kind = registered[1]
                logical = registered[0]
                expected = registered[2]
            elif (Path(absolute).suffix.lower() in {".py", ".pyc", ".pyd", ".dll"}
                    and any(absolute.startswith(prefix + os.sep) for prefix in self.runtime_roots)):
                # Normal installed interpreter/dependencies only, never a
                # material code loader. Source authentication stays normal.
                kind, logical, expected = "normal_runtime_code", None, None
            else:
                kind, logical, expected = "unregistered_file_dependency", None, None
                self.unknown.add(absolute)
        else:
            original, absolute = repr(raw_path), None
            kind, logical, expected = "unresolved_descriptor_dependency", None, None
            self.unknown.add(original)
        record = {"original_path": original, "absolute_path": absolute,
            "mode": mode, "flags": flags, "kind": kind,
            "declared_physical_ref": logical, "expected_sha256": expected}
        key = digest(canonical(record))
        if key not in self.entries:
            self.byte_count += len(canonical(record))
            if self.byte_count > MAX_FILE_CENSUS_BYTES:
                raise ValueError("capture_file_census_byte_bound")
            self.entries[key] = {**record, "open_count": 0}
        self.entries[key]["open_count"] += 1

    def result(self):
        return {"schema_version": "publication-python-file-census.v1",
            "scope": "Python-audit-open-only-not-universal-OS-I/O-proof",
            "actual_open_count": self.count, "distinct_open_count": len(self.entries),
            "declared_data_coverage": "same_declared_set" if not self.unknown else "UNKNOWN",
            "unknown_count": len(self.unknown), "entries": list(self.entries.values())}


def arguments():
    parser = argparse.ArgumentParser()
    for name in ("root", "database", "receipt", "collector", "resources", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("receipt-sha256", "script-sha256", "collector-sha256", "resources-sha256",
                 "run-id", "expected-report-sha256", "expected-decision-sha256"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--expected-registration-count", type=int, required=True)
    parser.add_argument("--_child", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args()


def worker(args):
    started = time.monotonic()
    root, output = safe_absolute(args.root), safe_absolute(args.output)
    database, receipt_path = safe_absolute(args.database), safe_absolute(args.receipt)
    receipt_ref = receipt_path.relative_to(root).as_posix()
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
                filename = getattr(module, "__file__", None)
                if filename:
                    path = safe_absolute(Path(filename))
                    relative = path.relative_to(root).as_posix()
                    values[relative] = file_sha(path)[0]
        return values

    collector_module = load_pinned(args.collector, args.collector_sha256, "_reviewed_native_collector46")
    resources_module = load_pinned(args.resources, args.resources_sha256, "_reviewed_publication_resources46")
    loaded_before = loaded_root_files()
    receipt_raw = history._managed_read(receipt_ref)
    resolved = resolve_product_receipt(receipt_raw, expected_root=root,
        read_resource=history._managed_read, expected_sha256=args.receipt_sha256)
    history.configure_retained_recipe_registry_from_validated_release(
        receipt_path=receipt_path, receipt_sha256=args.receipt_sha256)
    recipe.configure_graph_recipe_v3_from_validated_release(
        receipt_path=receipt_path, receipt_sha256=args.receipt_sha256)
    registry = resolved.value["evidence"]["retained_recipe_archives_v1"]["registry"]
    registry_raw = history._managed_read(registry["path"])
    if (digest(registry_raw) != registry["sha256"] or
            len(json.loads(registry_raw)["registrations"]) != args.expected_registration_count):
        raise ValueError("capture_exact_registry_changed")
    pins = {receipt_ref: args.receipt_sha256, registry["path"]: registry["sha256"],
        **dict(resolved.transport), **loaded_before}
    manifest = recipe.graph_recipe_manifest_v3()
    for value in (*manifest.source_files, *manifest.schema_files):
        pins[value.path] = value.payload_hash
    pins[manifest.registration.path] = manifest.registration.sha256

    def verify_pins():
        for reference, expected in pins.items():
            if digest(history._managed_read(reference)) != expected:
                raise ValueError("capture_source_pin_changed")
        if (file_sha(args.collector)[0] != args.collector_sha256
                or file_sha(args.resources)[0] != args.resources_sha256
                or file_sha(Path(__file__))[0] != args.script_sha256):
            raise ValueError("capture_helper_exit_pin_changed")

    verify_pins()
    guard = _ReadSourceGuard.capture()
    if guard is None or not guard.matches():
        raise ValueError("capture_source_guard_unavailable")
    owner, owner_code = quality.read_published_research_quality_in_session, quality.read_published_research_quality_in_session.__code__
    limits = collector_module.Limits(MAX_ACTUAL_SELECTS, MAX_ROWS_PER_QUERY,
        MAX_NATIVE_BYTES, MAX_SOURCE_FILE_BYTES, MAX_SOURCE_BYTES)
    authority = resources_module.OriginalPublicationResourceAuthority(trusted_root=root,
        bounds=resources_module.ResourceBounds(MAX_RESOURCES, MAX_SOURCE_FILE_BYTES, MAX_SOURCE_BYTES))
    engine = create_engine("sqlite+pysqlite://", poolclass=NullPool,
        creator=lambda: sqlite3.connect(database.as_uri() + "?mode=ro", uri=True))
    actual_count = 0
    try:
        with Session(engine) as session:
            connection = session.connection()
            connection.exec_driver_sql("PRAGMA query_only=ON")
            connection.exec_driver_sql("BEGIN")
            native = connection.connection.driver_connection
            if not isinstance(native, sqlite3.Connection) or not native.in_transaction:
                raise ValueError("capture_physical_snapshot_required")
            changes = native.total_changes
            closure = authority.resolve(session, args.run_id, receipt_ref=receipt_ref,
                receipt_sha256=args.receipt_sha256)
            files = FileCensus(root, closure)
            sys.addaudithook(files.audit)

            def actual_before(actual, cursor, statement, parameters, context, many):
                nonlocal actual_count
                if actual is not connection or many:
                    raise ValueError("capture_physical_connection_changed")
                actual_count += 1
                if actual_count > MAX_ACTUAL_SELECTS:
                    raise ValueError("capture_actual_query_bound")

            print(json.dumps({"phase": "normal_reader_and_resource_authority_ready",
                "registry_count": args.expected_registration_count,
                "resource_count": len(closure.entries), "receipt_sha256": args.receipt_sha256}), flush=True)
            read_start = time.monotonic()
            collector = collector_module.NativeCollector(session, limits=limits, trace_slot_owned=True)
            try:
                with collector:
                    event.listen(connection, "before_cursor_execute", actual_before)
                    files.active = True
                    try:
                        # Exactly one real normal registered quality consumer.
                        view = owner(session, args.run_id, as_of=datetime.now(timezone.utc))
                    finally:
                        files.active = False
                        event.remove(connection, "before_cursor_execute", actual_before)
                    collector.collect_sources(root, closure.source_files())
                captured = collector.snapshot()
                if (native.total_changes != changes or not native.in_transaction
                        or native.execute("PRAGMA query_only").fetchone() != (1,)):
                    raise ValueError("capture_native_snapshot_changed")
                # Validate the complete exact copies without invoking a seam
                # or pretending this authenticates actual frozen consumption.
                frozen_resources = authority.authorize_frozen(closure, captured["sources"])
                if frozen_resources.closure is not closure:
                    raise ValueError("capture_resource_carrier_identity_changed")
            finally:
                files.active = False
                session.rollback()
            read_ms = (time.monotonic() - read_start) * 1000
    finally:
        engine.dispose()
    if (view.status != "available" or view.decision is None or view.run_id != args.run_id
            or digest(view.decision.full_report_json.encode("utf-8")) != args.expected_report_sha256
            or view.decision.full_report_hash != args.expected_report_sha256
            or view.decision.decision_hash != args.expected_decision_sha256):
        raise ValueError("capture_original_report_or_decision_changed")
    if (owner is not quality.read_published_research_quality_in_session or owner.__code__ is not owner_code
            or not guard.matches()):
        raise ValueError("capture_normal_reader_or_guard_changed")
    verify_pins()
    loaded_after = loaded_root_files()
    if any(loaded_after.get(ref) != value for ref, value in loaded_before.items()):
        raise ValueError("capture_loaded_root_module_changed")
    material_ref = save(output / "native-material-private.json", captured, bound=MAX_MATERIAL_BYTES)
    resource_ref = save(output / "resources-private.json", asdict(closure), bound=MAX_SOURCE_BYTES)
    file_ref = save(output / "files-private.json", files.result(), bound=MAX_FILE_CENSUS_BYTES)
    quality_ref = save(output / "quality-private.json", json.loads(view.model_dump_json()), bound=16 * 1024 * 1024)
    native_complete = captured["observed_queries_status"] == "complete"
    result = {"schema_version": "publication-native-material-diagnostic.v1",
        "status": "complete_observed_native" if native_complete else "incomplete_native",
        "native_material": material_ref, "declared_resources": resource_ref,
        "python_file_census": file_ref, "original_quality": quality_ref,
        "report_sha256": args.expected_report_sha256,
        "report_bytes": len(view.decision.full_report_json.encode("utf-8")),
        "decision_sha256": args.expected_decision_sha256,
        "actual_query_count": actual_count, "distinct_query_count": len(captured["queries"]),
        "table_count": len(captured["schemas"]), "native_row_count": len(captured["rows"]),
        "native_material_accounted_bytes": captured["native_material_bytes"],
        "source_bytes": captured["source_bytes"], "source_file_count": len(captured["sources"]),
        "unresolved_count": len(captured["unresolved"]),
        "actual_file_open_count": files.count, "unknown_file_dependency_count": len(files.unknown),
        "resource_closure_sha256": closure.closure_sha256,
        "native_changes": 0, "physical_begin": True, "query_only": True,
        "registry": registry, "registry_count": args.expected_registration_count,
        "current_receipt_sha256": args.receipt_sha256,
        "current_source_pins": pins, "loaded_root_files_entry": loaded_before,
        "loaded_root_files_exit": loaded_after, "source_guard_entry_exit": "same",
        "helper_pins": {"collector": args.collector_sha256, "resources": args.resources_sha256},
        "read_ms": read_ms, "total_ms": (time.monotonic() - started) * 1000,
        "original_consume_count": 1, "frozen_consume_count": 0,
        "declared_resource_bytes_status": "same_exact_set",
        "python_observed_data_coverage": "same_declared_set" if not files.unknown else "UNKNOWN",
        "global_resource_closure_status": "UNKNOWN", "trusted_original_replay_status": "UNKNOWN",
        "complete_material_closure": "UNKNOWN", "serving_authority": False,
        "financial_qualification": False, "http_le_2s": "UNKNOWN"}
    receipt = save(output / "receipt.json", result, bound=4 * 1024 * 1024)
    print(json.dumps({"phase": result["status"], "actual_query_count": actual_count,
        "distinct_query_count": len(captured["queries"]), "table_count": len(captured["schemas"]),
        "native_row_count": len(captured["rows"]), "unresolved_count": len(captured["unresolved"]),
        "unknown_file_dependency_count": len(files.unknown), "material_sha256": material_ref["sha256"],
        "receipt_sha256": receipt["sha256"], "report_sha256": args.expected_report_sha256}), flush=True)
    if not native_complete:
        raise ValueError("capture_observed_native_incomplete_private_evidence_preserved")


def main():
    args = arguments()
    for value in (args.receipt_sha256, args.script_sha256, args.collector_sha256,
            args.resources_sha256, args.expected_report_sha256, args.expected_decision_sha256):
        if not re.fullmatch(r"[a-f0-9]{64}", value):
            raise ValueError("capture_explicit_sha_required")
    script = safe_absolute(Path(__file__))
    if file_sha(script)[0] != args.script_sha256 or args.expected_registration_count < 1:
        raise ValueError("capture_reviewed_script_or_registry_pin_changed")
    if args._child:
        worker(args)
        return
    root = safe_absolute(args.root)
    output = safe_absolute(args.output, must_exist=False)
    if not output.relative_to(root).as_posix().startswith("artifacts/market-risk-implementation-20261007/B2/"):
        raise ValueError("capture_private_artifact_destination_required")
    for helper, expected in ((args.collector, args.collector_sha256), (args.resources, args.resources_sha256)):
        if file_sha(safe_absolute(helper))[0] != expected:
            raise ValueError("capture_reviewed_helper_changed")
    output.mkdir(parents=True, exist_ok=False)
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    command = [sys.executable, "-X", "utf8", "-B", str(script), *sys.argv[1:], "--_child"]
    started = time.monotonic()
    with (output / "execution-private.log").open("xb") as log:
        child = subprocess.Popen(command, cwd=root, env=environment, stdout=log, stderr=log,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            code = child.wait(timeout=BUDGET_SECONDS)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            code = -90
    outcome = {"phase": "complete_observed_native_only" if code == 0 else "failed_private_evidence_preserved",
        "exit_code": code, "elapsed_ms": (time.monotonic() - started) * 1000,
        "script_sha256": args.script_sha256, "receipt_sha256": args.receipt_sha256,
        "budget_seconds": BUDGET_SECONDS, "max_actual_selects": MAX_ACTUAL_SELECTS,
        "max_rows_per_query": MAX_ROWS_PER_QUERY, "max_native_bytes": MAX_NATIVE_BYTES,
        "max_source_file_bytes": MAX_SOURCE_FILE_BYTES, "max_source_bytes": MAX_SOURCE_BYTES,
        "max_resources": MAX_RESOURCES, "max_material_bytes": MAX_MATERIAL_BYTES,
        "max_file_events": MAX_FILE_EVENTS, "max_file_census_bytes": MAX_FILE_CENSUS_BYTES,
        "complete_material_closure": "UNKNOWN", "serving_authority": False}
    save(output / "supervisor.json", outcome, bound=16384)
    print(json.dumps(outcome), flush=True)
    raise SystemExit(0 if code == 0 else 1)


if __name__ == "__main__":
    main()
