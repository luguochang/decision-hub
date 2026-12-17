"""File-only, hash-bound retention prepare; product startup/migrations are separate.

Rebuild an isolated original view from authenticated installed hashes. The existing
producer runs from that view before applying an overlay, preserving its semantics.
The relocated receipt is preparation evidence, never an installed release receipt.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import re
import sqlite3
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from types import ModuleType, SimpleNamespace
from typing import Any

PREFIX = "packages/kernel/research_recipe_versions/"
ARCHIVE_PRODUCER = "packages/kernel/decision_hub_kernel/application/research_recipe_archive.py"
SHA = re.compile(r"[a-f0-9]{64}")
PROVENANCE_CODEC = "packages/kernel/decision_hub_kernel/application/product_release_provenance.py"


@contextmanager
def original_archive_producer(root: Path, mirror: Path, inventory: dict[str, str], *, v2: bool):
    """File-only isolated borrowing; business modules still come from originals.

    This command owns its process. Never overlay this namespace in a running
    application: current modules are restored even when original admission fails.
    """
    def names(name: str) -> bool:
        return name == "packages" or name.startswith("packages.")
    existing = {name: module for name, module in sys.modules.copy().items() if names(name)}
    prior_path = list(sys.path)
    pins: dict[str, str] = {}
    try:
        for name in existing:
            del sys.modules[name]
        sys.path.insert(0, str(mirror))
        package = "packages.kernel.decision_hub_kernel.application"
        for name in ("packages", "packages.kernel", "packages.kernel.decision_hub_kernel", package):
            parent = importlib.import_module(name)
            expected = (mirror / name.replace(".", "/")).resolve()
            if (list(parent.__path__) != [str(expected)]
                    or not isinstance(parent.__file__, str)
                    or Path(parent.__file__).resolve() != expected / "__init__.py"):
                raise ValueError("retention_original_namespace_invalid")
        if v2:
            # These are explicit producer dependencies of this new code epoch;
            # they never become missing historical business-source substitutes.
            for relative in (PROVENANCE_CODEC, ARCHIVE_PRODUCER):
                raw = read(scoped(root, relative))
                if inventory.get(relative) != digest(raw):
                    raise ValueError("retention_current_producer_unvalidated")
                pins[relative] = digest(raw)
                name = relative.removesuffix(".py").replace("/", ".")
                module = ModuleType(name)
                module.__package__ = package
                module.__file__ = str(
                    root / relative if relative == PROVENANCE_CODEC else mirror / relative
                )
                sys.modules[name] = module
                setattr(parent, name.rsplit(".", 1)[1], module)
                exec(compile(raw, str(root / relative), "exec"), module.__dict__)
            producer = sys.modules[ARCHIVE_PRODUCER.removesuffix(".py").replace("/", ".")]
        else:
            producer = importlib.import_module(package + ".research_recipe_archive")
            if (not isinstance(producer.__file__, str)
                    or Path(producer.__file__).resolve()
                    != scoped(mirror, ARCHIVE_PRODUCER).resolve()):
                raise ValueError("retention_original_namespace_invalid")
        yield producer, pins
        for relative, expected in pins.items():
            if digest(read(scoped(root, relative))) != expected:
                raise ValueError("retention_current_producer_changed")
    finally:
        for name in list(sys.modules):
            if names(name):
                del sys.modules[name]
        sys.modules.update(existing)
        sys.path[:] = prior_path


def is_recipe_manifest_input(name: str) -> bool:
    """Match paths observable by the original producer's default v2 manifest.

    Its AST resolver reads packages Python and its schema scan reads only
    contracts/schemas JSON/YAML. Full product and component source guards remain
    independent of which changes are routed to this recipe producer.
    """
    suffix = PurePosixPath(name).suffix
    return (name.startswith("packages/") and suffix == ".py") or (
        name.startswith("contracts/schemas/") and suffix in {".json", ".yaml", ".yml"}
    )


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def io_path(path):
    return Path("\\\\?\\" + str(path.absolute())) if os.name == "nt" else path


def read(path):
    return io_path(path).read_bytes()


def scoped(root, relative):
    name = PurePosixPath(relative)
    if (
        not relative
        or "\\" in relative
        or ":" in relative
        or name.is_absolute()
        or any(part in ("", ".", "..") for part in relative.split("/"))
    ):
        raise ValueError("retention_path_invalid")
    path = root.joinpath(*name.parts)
    for item in (path, *path.parents):
        if item == root:
            break
        if io_path(item).exists() and (
            io_path(item).is_symlink()
            or getattr(io_path(item).lstat(), "st_file_attributes", 0) & 0x400
        ):
            raise ValueError("retention_linked_path")
    return path


def publish(path, raw):
    io_path(path.parent).mkdir(parents=True, exist_ok=True)
    if io_path(path).exists():
        if read(path) != raw:
            raise ValueError("retention_immutable_destination_changed")
        return
    # The complete, flushed same-directory file is atomically linked into place.
    # link() creates a new name only: it cannot overwrite an old release resource.
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with io_path(temporary).open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(io_path(temporary), io_path(path))
        except FileExistsError:
            if read(path) != raw:
                raise ValueError("retention_immutable_destination_changed") from None
    finally:
        io_path(temporary).unlink(missing_ok=True)


def registry_rows(registry):
    if (type(registry) is not dict or set(registry) != {"schema_version", "registrations"}
            or registry["schema_version"] not in {"research-retained-recipe-registry.v1", "research-retained-recipe-registry.v2"}
            or type(registry["registrations"]) is not list or len(registry["registrations"]) > 256):
        raise ValueError("retention_registry_invalid")
    rows, graphs = {}, set()
    v2 = registry["schema_version"] == "research-retained-recipe-registry.v2"
    for row in registry["registrations"]:
        if (type(row) is not dict or set(row) != {
                "directory", "index_hash", "graph_hash", "selector_hash", "private_original_orm"}
                or any(type(row[key]) is not str or SHA.fullmatch(row[key]) is None
                       for key in ("directory", "index_hash", "graph_hash", "selector_hash"))
                or not v2 and (row["directory"] != row["graph_hash"] or row["graph_hash"] in graphs)
                or row["private_original_orm"] is not True or row["directory"] in rows):
            raise ValueError("retention_registry_invalid")
        rows[row["directory"]] = row
        graphs.add(row["graph_hash"])
    if registry["registrations"] != sorted(rows.values(), key=(lambda row: (row["graph_hash"], row["directory"]))
                                           if v2 else (lambda row: row["graph_hash"])):
        raise ValueError("retention_registry_invalid")
    return rows


def union_registries(*registries):
    rows = {}
    v2 = any(registry["schema_version"] == "research-retained-recipe-registry.v2" for registry in registries)
    for registry in registries:
        for key, row in registry_rows(registry).items():
            if key in rows and rows[key] != row:
                raise ValueError("retention_registry_union_conflict")
            rows[key] = row
    return {"schema_version": f"research-retained-recipe-registry.v{2 if v2 else 1}",
            "registrations": sorted(rows.values(), key=(lambda row: (row["graph_hash"], row["directory"]))
                                    if v2 else (lambda row: row["graph_hash"]))}


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def compatible_v3_capture_registry(prior_registry, captured_registry, capture_directory, *, older):
    """Retain all current rows; an older recovery never replaces a registered identity."""
    rows, old_rows = registry_rows(captured_registry), registry_rows(prior_registry)
    if (capture_directory not in rows or set(rows) - set(old_rows) - {capture_directory}
            or any(rows[key] != old_rows[key] for key in set(rows) & set(old_rows))
            or not older and set(rows) != set(old_rows) | {capture_directory}):
        raise ValueError("retention_v3_capture_prior_registry_changed")


def retained_v3_installation_directory(graph_hash, installation_receipt, installed_pointer):
    if type(graph_hash) is not str or SHA.fullmatch(graph_hash) is None:
        raise ValueError("retention_v3_capture_directory_invalid")
    for ref in (installation_receipt, installed_pointer):
        if (type(ref) is not dict or set(ref) != {"path", "sha256"}
                or type(ref["sha256"]) is not str or SHA.fullmatch(ref["sha256"]) is None):
            raise ValueError("retention_v3_capture_directory_invalid")
        name = ref["path"]
        if (type(name) is not str or not name or PurePosixPath(name).is_absolute()
                or PurePosixPath(name).as_posix() != name
                or any(part in {"", ".", ".."} for part in name.split("/"))
                or re.search(r'[\\\x00-\x1f<>:"|?*]', name)):
            raise ValueError("retention_v3_capture_directory_invalid")
    return digest(canonical({"schema_version": "retained-v3-installation-key.v1", "graph_hash": graph_hash,
                             "installation_receipt": installation_receipt, "installed_pointer": installed_pointer})[:-1])


def selected_v3_retention_proof(root: Path, database: Path, registry, captured=None):
    """Indexed, bounded original observation; a matching graph alone is insufficient."""
    database = database.absolute()
    scoped(root, database.relative_to(root).as_posix())
    effective = registry if captured is None else union_registries(registry, captured["registry"])
    registrations = registry_rows(effective)
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, isolation_level=None)
    rows, native_rows, total, run_count, legacy_count = [], [], 0, 0, 0
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        enumeration = "SELECT DISTINCT run_id FROM run_role_outputs ORDER BY run_id"
        plan = connection.execute("EXPLAIN QUERY PLAN " + enumeration).fetchall()
        lookup = ("SELECT output_id,run_id,role,schema_version,payload_json,payload_hash,created_at "
                  "FROM run_role_outputs WHERE run_id=? AND role='graph_recipe_selection'")
        point_plan = connection.execute("EXPLAIN QUERY PLAN " + lookup, ("coverage-plan",)).fetchall()
        if (not any("COVERING INDEX" in row[3].upper() for row in plan)
                or not any("SEARCH " in row[3].upper() and "RUN_ID=?" in row[3].upper()
                           and "ROLE=?" in row[3].upper() for row in point_plan)):
            raise ValueError("retention_selection_covering_index_required")
        for (run_id,) in connection.execute(enumeration):
            run_count += 1
            originals = connection.execute(lookup, (run_id,)).fetchall()
            if len(originals) > 1:
                raise ValueError("retention_selection_original_invalid")
            for output_id, saved_run, role, schema, encoded, expected, created in originals:
                if (any(type(item) is not str for item in (
                        output_id, saved_run, role, schema, encoded, expected, created))
                        or SHA.fullmatch(expected) is None
                        or schema not in {"research-graph-recipe-selection.v2", "research-graph-recipe-selection.v3"}):
                    raise ValueError("retention_selection_original_invalid")
                if len(native_rows) >= 4096:
                    raise ValueError("retention_selection_observation_limit")
                raw = encoded.encode()
                total += len(raw)
                if len(raw) > 1024 * 1024 or total > 16 * 1024 * 1024:
                    raise ValueError("retention_selection_observation_limit")
                value = json.loads(encoded)
                version = 2 if schema == "research-graph-recipe-selection.v2" else 3
                if (digest(raw) != expected or canonical(value)[:-1] != raw
                        or not isinstance(value, dict) or value.get("schema_version") != schema
                        or value.get("run_id") != saved_run or saved_run != run_id
                        or value.get("recipe_version") != f"research-graph-projection.v{version}"
                        or role != "graph_recipe_selection"
                        or output_id != "graph_recipe_selection_" + expected
                        or not isinstance(value.get("manifest"), dict)
                        or value["manifest"].get("schema_version") != f"research-graph-recipe-manifest.v{version}"
                        or value.get("dependency_hash") != digest(canonical(value["manifest"])[:-1])):
                    raise ValueError("retention_selection_original_invalid")
                if version == 2 and (
                        set(value) != {"schema_version", "run_id", "recipe_version", "original_task_ref",
                                       "original_pack_ref", "manifest", "dependency_hash", "recorded_at"}
                        or set(value["manifest"]) != {"schema_version", "source_files", "schema_files", "runtime_versions"}):
                    raise ValueError("retention_selection_original_invalid")
                native_rows.append([output_id, saved_run, role, schema, encoded, expected, created])
                if version == 2:
                    legacy_count += 1
                    continue
                graph_hash = value["dependency_hash"]
                candidates = [row for row in registrations.values() if row["graph_hash"] == graph_hash]
                if not candidates:
                    raise ValueError("retention_selected_v3_not_registered")
                matched = []
                for registration in candidates:
                    name = PREFIX + registration["directory"] + "/release.json"
                    index_raw = (captured["payloads"][name]
                                 if captured is not None and name in captured["payloads"]
                                 else read(scoped(root, name)))
                    if digest(index_raw) != registration["index_hash"]:
                        raise ValueError("retention_selected_v3_index_changed")
                    index = json.loads(index_raw)
                    binding = index.get("installation_binding", {})
                    if (index.get("graph_recipe_dependency_hash") != graph_hash
                            or registration["directory"] != graph_hash and registration["directory"] !=
                            retained_v3_installation_directory(graph_hash, binding.get("receipt"), binding.get("pointer"))):
                        raise ValueError("retention_v3_capture_directory_invalid")
                    if (index.get("graph_recipe_manifest") == value["manifest"]
                            and binding.get("receipt") == value.get("installation_receipt")
                            and binding.get("pointer") == value.get("installed_pointer")
                            and type(value.get("installation_receipt")) is dict
                            and type(value.get("installed_pointer")) is dict):
                        matched.append(registration)
                if not matched:
                    raise ValueError("retention_selected_v3_installation_mismatch")
                if len(matched) != 1:
                    raise ValueError("retention_selected_v3_installation_ambiguous")
                registration = matched[0]
                rows.append({"output_id": output_id, "run_id": saved_run, "schema_version": schema,
                             "payload_hash": expected, "created_at": created,
                             "dependency_hash": graph_hash,
                             "installation_receipt": value["installation_receipt"],
                             "installed_pointer": value["installed_pointer"],
                             "archive_directory": registration["directory"],
                             "archive_index_hash": registration["index_hash"]})
        if not connection.in_transaction or connection.total_changes != 0:
            raise ValueError("retention_selection_snapshot_incomplete")
    finally:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        changes = connection.total_changes
        connection.close()
    return {"schema_version": "selected-v3-retention-coverage.v1", "mode": "ro/query_only",
            "indexed_run_enumeration": True, "indexed_run_role_lookup": True,
            "physical_BEGIN": True, "total_changes": changes, "run_count": run_count,
            "native_selection_count": len(native_rows), "validated_v2_count": legacy_count,
            "native_selections_sha256": digest(canonical(native_rows)),
            "selection_count": len(rows), "selection_payload_bytes": total,
            "rows": rows, "rows_sha256": digest(canonical(rows)),
            "covers_graph_and_exact_installation": True, "publication_qualified": False}


def load_v3_capture(root, args, prior, prior_registry, inventory):
    supplied = (args.captured_v3_preparation, args.captured_v3_preparation_sha256,
                args.captured_v3_source_root)
    if not any(supplied):
        return None
    if not all(supplied):
        raise ValueError("retention_v3_capture_arguments_incomplete")
    capture_path = args.captured_v3_preparation.absolute()
    capture_root = args.captured_v3_source_root.absolute()
    for path in (capture_path, capture_root):
        scoped(root, path.relative_to(root).as_posix())
        if not path.is_relative_to(root / "artifacts"):
            raise ValueError("retention_v3_capture_scope_invalid")
    raw = read(capture_path)
    if digest(raw) != args.captured_v3_preparation_sha256:
        raise ValueError("retention_v3_capture_preparation_changed")
    plan = json.loads(raw)
    if type(plan) is dict and plan.get("schema_version") == "product-retained-v3-capture-set.v1":
        if (set(plan) != {"schema_version", "captures"} or type(plan["captures"]) is not list
                or not 1 <= len(plan["captures"]) <= 16
                or getattr(args, "selection_database", None) is None):
            raise ValueError("retention_v3_capture_set_invalid")
        members, seen, payloads, aggregate_registry = [], set(), {}, prior_registry
        total = 0
        for item in plan["captures"]:
            if (type(item) is not dict or set(item) != {"preparation", "source_root"}
                    or type(item["preparation"]) is not dict
                    or set(item["preparation"]) != {"path", "sha256"}
                    or type(item["preparation"]["path"]) is not str or type(item["source_root"]) is not str
                    or type(item["preparation"]["sha256"]) is not str
                    or SHA.fullmatch(item["preparation"]["sha256"]) is None):
                raise ValueError("retention_v3_capture_set_invalid")
            member_path = scoped(root, item["preparation"]["path"])
            member_root = scoped(root, item["source_root"])
            if (not member_path.is_relative_to(capture_root) or not member_root.is_relative_to(capture_root)
                    or member_path == capture_path or str(member_path) in seen):
                raise ValueError("retention_v3_capture_set_scope_invalid")
            seen.add(str(member_path))
            member_raw = read(member_path)
            member_plan = json.loads(member_raw)
            if type(member_plan) is not dict or "schema_version" in member_plan:
                raise ValueError("retention_v3_capture_set_nested_forbidden")
            child_args = SimpleNamespace(**vars(args))
            child_args.captured_v3_preparation = member_path
            child_args.captured_v3_preparation_sha256 = item["preparation"]["sha256"]
            child_args.captured_v3_source_root = member_root
            member = load_v3_capture(root, child_args, prior, prior_registry, inventory)
            if any(value["capture_directory"] == member["capture_directory"]
                   or value["graph_hash"] == member["graph_hash"]
                   and value["installation_binding"] == member["installation_binding"] for value in members):
                raise ValueError("retention_v3_capture_set_duplicate_installation")
            aggregate_registry = union_registries(aggregate_registry, member["registry"])
            for name, content in member["payloads"].items():
                if name in payloads and payloads[name] != content:
                    raise ValueError("retention_v3_capture_set_resource_conflict")
                if name not in payloads:
                    total += len(content)
                    if total > 128 * 1024 * 1024:
                        raise ValueError("retention_v3_capture_set_observation_limit")
                    payloads[name] = content
            members.append(member)
        aggregate_raw = canonical(aggregate_registry)
        aggregate_sha = digest(aggregate_raw)
        aggregate_ref = {"path": PREFIX + "registries/" + aggregate_sha + ".json", "sha256": aggregate_sha}
        payloads[aggregate_ref["path"]] = aggregate_raw
        captured = {"path": capture_path, "root": capture_root, "raw": raw, "sha256": args.captured_v3_preparation_sha256,
                    "payloads": payloads, "registry": aggregate_registry, "registry_ref": aggregate_ref,
                    "members": members, "producer_raw": members[0]["producer_raw"],
                    "producer_sources": members[0]["producer_sources"],
                    "capture_prior_receipt_sha256": None,
                    "older_authenticated_capture": any(member["older_authenticated_capture"] for member in members)}
        verify_v3_capture(root, captured)
        return captured
    if (type(plan) is not dict or set(plan) != {
            "changed", "archived_graph_hash", "registry_ref", "install_sources", "shared_source_guards",
            "prior_receipt_sha256", "retained_authority_configured"}
            or plan["changed"] is not True or plan["retained_authority_configured"] is not False
            or type(plan["prior_receipt_sha256"]) is not str
            or SHA.fullmatch(plan["prior_receipt_sha256"]) is None
            or plan["shared_source_guards"] != {} or type(plan["install_sources"]) is not dict
            or not plan["install_sources"] or type(plan["archived_graph_hash"]) is not str
            or SHA.fullmatch(plan["archived_graph_hash"]) is None):
        raise ValueError("retention_v3_capture_plan_invalid")
    older = plan["prior_receipt_sha256"] != args.prior_receipt_sha256
    if older and getattr(args, "selection_database", None) is None:
        raise ValueError("retention_v3_older_capture_requires_selection_coverage")
    ref = plan["registry_ref"]
    if (type(ref) is not dict or set(ref) != {"path", "sha256"}
            or type(ref["sha256"]) is not str or SHA.fullmatch(ref["sha256"]) is None
            or ref["path"] != PREFIX + "registries/" + ref["sha256"] + ".json"):
        raise ValueError("retention_v3_capture_registry_invalid")
    payloads = {}
    for name, expected in plan["install_sources"].items():
        if type(expected) is not str or SHA.fullmatch(expected) is None:
            raise ValueError("retention_v3_capture_source_invalid")
        original = read(scoped(capture_root, name))
        if digest(original) != expected:
            raise ValueError("retention_v3_capture_source_changed")
        payloads[name] = original
    if plan["install_sources"].get(ref["path"]) != ref["sha256"]:
        raise ValueError("retention_v3_capture_registry_invalid")
    registry = json.loads(payloads[ref["path"]])
    if canonical(registry) != payloads[ref["path"]]:
        raise ValueError("retention_v3_capture_registry_invalid")
    rows = registry_rows(registry)
    graph_hash = plan["archived_graph_hash"]
    candidates = [row for row in rows.values() if row["graph_hash"] == graph_hash
                  and PREFIX + row["directory"] + "/release.json" in payloads]
    if len(candidates) != 1:
        raise ValueError("retention_v3_capture_identity_ambiguous")
    registration = candidates[0]
    capture_directory = registration["directory"]
    compatible_v3_capture_registry(prior_registry, registry, capture_directory, older=older)
    prefix = PREFIX + capture_directory + "/"
    index_name = prefix + "release.json"
    if plan["install_sources"].get(index_name) != registration["index_hash"]:
        raise ValueError("retention_v3_capture_index_invalid")
    index = json.loads(payloads[index_name])
    # Load only the frozen, stdlib-only producer. Never import product packages or
    # execute the original-view V2 producer as if it understood the new V3 codec.
    producer_path = scoped(root, ARCHIVE_PRODUCER)
    producer_raw = read(producer_path)
    if inventory.get(ARCHIVE_PRODUCER) != digest(producer_raw):
        raise ValueError("retention_v3_capture_validator_changed")
    module_name = "_product_v3_capture_validator_" + uuid.uuid4().hex
    package = ModuleType(module_name)
    package.__path__ = []  # type: ignore[attr-defined]
    sys.modules[module_name] = package
    loaded = [module_name]
    producer_pins = {ARCHIVE_PRODUCER: digest(producer_raw)}
    try:
        for relative in (PROVENANCE_CODEC, ARCHIVE_PRODUCER):
            original = read(scoped(root, relative))
            if inventory.get(relative) != digest(original):
                raise ValueError("retention_v3_capture_validator_changed")
            producer_pins[relative] = digest(original)
            child_name = relative.rsplit("/", 1)[1].removesuffix(".py")
            qualified = module_name + "." + child_name
            child = ModuleType(qualified)
            child.__package__ = module_name
            child.__file__ = str(root / relative)
            sys.modules[qualified] = child
            loaded.append(qualified)
            setattr(package, child_name, child)
            exec(compile(original, str(root / relative), "exec"), child.__dict__)
        module = sys.modules[module_name + ".research_recipe_archive"]
        declared = module._v3_stored_files(index)
        if (index["graph_recipe_dependency_hash"] != graph_hash
                or index["selector_identity"]["implementation_hash"] != registration["selector_hash"]
                or set(payloads) != {ref["path"], index_name} | {prefix + "root/" + name for name in declared}):
            raise ValueError("retention_v3_capture_closure_invalid")
        originals = {name: payloads[prefix + "root/" + name] for name in declared}
        captured_receipt, _ = module._validate_retained_v3_installation(index, originals, expected_root=root)
        binding = index["installation_binding"]["receipt"]
        if capture_directory != graph_hash and capture_directory != retained_v3_installation_directory(
                graph_hash, binding, index["installation_binding"]["pointer"]):
            raise ValueError("retention_v3_capture_directory_invalid")
        if (binding["sha256"] != plan["prior_receipt_sha256"]
                or originals[binding["path"]] != read(scoped(root, binding["path"]))
                or not older and (
                    binding["path"] != args.prior_receipt_path.absolute().relative_to(root).as_posix()
                    or captured_receipt != prior)):
            raise ValueError("retention_v3_capture_prior_receipt_changed")
    finally:
        for name in reversed(loaded):
            sys.modules.pop(name, None)
    for relative, expected in producer_pins.items():
        if digest(read(scoped(root, relative))) != expected:
            raise ValueError("retention_v3_capture_validator_changed")
    captured = {"path": capture_path, "root": capture_root, "raw": raw, "payloads": payloads,
                "registry": registry, "registry_ref": ref, "producer_raw": producer_raw,
                "producer_sources": producer_pins,
                "sha256": args.captured_v3_preparation_sha256,
                "capture_prior_receipt_sha256": plan["prior_receipt_sha256"],
                "capture_directory": capture_directory,
                "graph_hash": graph_hash,
                "installation_binding": index["installation_binding"],
                "older_authenticated_capture": older}
    verify_v3_capture(root, captured)
    return captured


def verify_v3_capture(root, captured):
    if captured is None:
        return
    if captured.get("members") is not None:
        if read(captured["path"]) != captured["raw"]:
            raise ValueError("retention_v3_capture_changed_during_prepare")
        for member in captured["members"]:
            verify_v3_capture(root, member)
        return
    if (read(captured["path"]) != captured["raw"]
            or read(scoped(root, ARCHIVE_PRODUCER)) != captured["producer_raw"]
            or any(digest(read(scoped(root, name))) != expected
                   for name, expected in captured["producer_sources"].items())
            or any(read(scoped(captured["root"], name)) != raw
                   for name, raw in captured["payloads"].items())):
        raise ValueError("retention_v3_capture_changed_during_prepare")


def merge_v3_capture(root, preparation_root, registry, installed, captured, *, install_candidates):
    # All registry conflicts are resolved before any capture candidate is published.
    registry = union_registries(registry, captured["registry"])
    for name, raw in captured["payloads"].items():
        expected = digest(raw)
        if name in installed and installed[name] != expected:
            raise ValueError("retention_v3_capture_install_conflict")
    union_raw = canonical(registry)
    union_hash = digest(union_raw)
    reference = {"path": PREFIX + "registries/" + union_hash + ".json", "sha256": union_hash}
    payloads = dict(captured["payloads"])
    payloads[reference["path"]] = union_raw
    for name, raw in payloads.items():
        publish(scoped(preparation_root, name), raw)
        if install_candidates:
            publish(scoped(root, name), raw)
        installed[name] = digest(raw)
    extras = dict(installed)
    extras[reference["path"]] = union_hash
    return registry, reference, extras


def selection_usage_proof(
    root: Path, database: Path, candidate_graph_hash: str,
) -> dict[str, Any]:
    """Observe all persisted selections in one physical, write-denied snapshot.

    This supplies only an absence proof for a newly prepared V2 capsule. It
    never authenticates execution, publication, or a model's reported census.
    """
    database = database.absolute()
    scoped(root, database.relative_to(root).as_posix())
    if not database.is_file() or SHA.fullmatch(candidate_graph_hash) is None:
        raise ValueError("retention_selection_database_invalid")
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, isolation_level=None)
    connection.execute("PRAGMA query_only=ON")
    denied = {
        sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE,
        sqlite3.SQLITE_CREATE_TABLE, sqlite3.SQLITE_CREATE_TEMP_TABLE,
        sqlite3.SQLITE_DROP_TABLE, sqlite3.SQLITE_ALTER_TABLE,
        sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH,
    }
    connection.set_authorizer(
        lambda action, *_args: (  # pyright: ignore[reportUnknownLambdaType]
            sqlite3.SQLITE_DENY if action in denied else sqlite3.SQLITE_OK
        )
    )
    rows, total = [], 0
    try:
        connection.execute("BEGIN")
        if (not connection.in_transaction
                or connection.execute("PRAGMA query_only").fetchone()[0] != 1):
            raise ValueError("retention_selection_snapshot_required")
        selected = connection.execute(
            "SELECT output_id,run_id,role,schema_version,payload_json,payload_hash,created_at "
            "FROM run_role_outputs WHERE role='graph_recipe_selection' ORDER BY output_id"
        )
        for output_id, run_id, role, schema, encoded, expected, created_at in selected:
            if len(rows) >= 4096 or not isinstance(encoded, str):
                raise ValueError("retention_selection_observation_limit")
            raw = encoded.encode("utf-8")
            total += len(raw)
            if len(raw) > 1024 * 1024 or total > 16 * 1024 * 1024:
                raise ValueError("retention_selection_observation_limit")
            if (not isinstance(expected, str) or SHA.fullmatch(expected) is None
                    or digest(raw) != expected):
                raise ValueError("retention_selection_original_changed")
            value = json.loads(encoded)
            version = {
                "research-graph-recipe-selection.v2": "research-graph-projection.v2",
                "research-graph-recipe-selection.v3": "research-graph-projection.v3",
            }.get(schema)
            if (version is None or not isinstance(value, dict)
                    or value.get("schema_version") != schema or value.get("run_id") != run_id
                    or value.get("recipe_version") != version or role != "graph_recipe_selection"
                    or canonical(value)[:-1] != raw
                    or output_id != "graph_recipe_selection_" + expected
                    or not isinstance(value.get("manifest"), dict)
                    or value.get("dependency_hash") != digest(canonical(value["manifest"])[:-1])):
                raise ValueError("retention_selection_original_invalid")
            rows.append({"output_id": output_id, "run_id": run_id, "schema_version": schema,
                         "payload_hash": expected, "created_at": created_at,
                         "dependency_hash": value["dependency_hash"]})
        if not rows or not connection.in_transaction or connection.total_changes != 0:
            raise ValueError("retention_selection_snapshot_incomplete")
    finally:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        changes, closed = connection.total_changes, not connection.in_transaction
        connection.close()
    return {"database": str(database), "mode": "ro", "query_only": True, "physical_BEGIN": True,
            "rollback": closed, "total_changes": changes, "selection_count": len(rows),
            "selection_payload_bytes": total, "rows": rows, "rows_sha256": digest(canonical(rows)),
            "candidate_graph_hash": candidate_graph_hash,
            "candidate_v2_selected": any(
                row["schema_version"] == "research-graph-recipe-selection.v2"
                and row["dependency_hash"] == candidate_graph_hash for row in rows)}


def prepare(args):
    root = args.repository_root.absolute()
    stage = args.output_directory.absolute()
    if not stage.is_relative_to(root / "artifacts") or stage.exists():
        raise ValueError("retention_fresh_artifact_directory_required")
    pointer_raw = read(root / "data/product-local/installed-release-receipt.json")
    pointer = json.loads(pointer_raw)
    if (
        pointer["schema_version"] != "product-installed-release-pointer.v1"
        or Path(pointer["repository_root"]).resolve() != root.resolve()
        or pointer["receipt_path"]
        != args.prior_receipt_path.absolute().relative_to(root).as_posix()
        or pointer["receipt_sha256"] != args.prior_receipt_sha256
    ):
        raise ValueError("retention_installed_pointer_identity_changed")
    prior_raw = read(args.prior_receipt_path)
    if digest(prior_raw) != args.prior_receipt_sha256:
        raise ValueError("retention_prior_receipt_changed")
    sys.path.insert(0, str(root))
    from packages.kernel.decision_hub_kernel.application.product_release_provenance import (
        resolve_product_receipt,
    )
    resolved_prior = resolve_product_receipt(
        prior_raw, expected_root=root, expected_sha256=args.prior_receipt_sha256,
        read_resource=lambda name: read(scoped(root, name)),
    )
    prior = dict(resolved_prior.value)
    reference = prior["evidence"]["retained_recipe_archives_v1"]["registry"]
    registry_raw = read(scoped(root, reference["path"]))
    if (
        digest(registry_raw) != reference["sha256"]
        or prior["sources"].get(reference["path"]) != reference["sha256"]
    ):
        raise ValueError("retention_prior_registry_changed")
    registry = json.loads(registry_raw)
    inventory = json.loads(read(args.source_inventory))
    captured = load_v3_capture(root, args, prior, registry, inventory)
    selected_v3_coverage = None
    if getattr(args, "selection_database", None) is not None:
        # Before publishing/installing any candidate. Prior/current manifest
        # hashes do not substitute for the saved V3 installation identity.
        selected_v3_coverage = selected_v3_retention_proof(
            root, args.selection_database, registry, captured,
        )
    originals = [path.absolute() for path in args.original_source_root]
    for original in originals:
        if not original.is_relative_to(root / "artifacts") or original.is_symlink():
            raise ValueError("retention_original_source_scope_invalid")
    # Known archive bytes are eligible only when they match the *installed*
    # original hash. Their age or file name by itself grants no authority.
    archived = {}
    for registration in registry["registrations"]:
        prefix = PREFIX + registration["directory"] + "/"
        raw = read(scoped(root, prefix + "release.json"))
        if digest(raw) != registration["index_hash"]:
            raise ValueError("retention_prior_index_changed")
        index = json.loads(raw)
        for name in index["stored_files"]:
            archived[(name, index["all_files"][name])] = prefix + "root/" + name
    stage.mkdir(parents=True)
    mirror = stage / "original-view"
    for name, expected in resolved_prior.transport.items():
        raw = read(scoped(root, name))
        if digest(raw) != expected:
            raise ValueError("retention_prior_transport_changed")
        publish(scoped(mirror, name), raw)
    unavailable = []
    original_sources = {}
    for name, expected in prior["sources"].items():
        candidates = [scoped(root, name)] + [scoped(original, name) for original in originals]
        archive = archived.get((name, expected))
        if archive:
            candidates.append(scoped(root, archive))
        raw = next(
            (
                read(path)
                for path in candidates
                if io_path(path).is_file() and digest(read(path)) == expected
            ),
            None,
        )
        if raw is None:
            unavailable.append({"path": name, "expected_sha256": expected})
        else:
            publish(scoped(mirror, name), raw)
            original_sources[name] = expected
    changes = []
    for name in sorted(set(prior["sources"]) | set(inventory)):
        if (name.startswith(PREFIX) or not is_recipe_manifest_input(name)
                or prior["sources"].get(name) == inventory.get(name)):
            continue
        baseline, candidate_hash = prior["sources"].get(name), inventory.get(name)
        # Only original recipe/selector imports are needed for this producer.
        # Unavailable unrelated UI bytes must not be substituted or fabricated.
        if baseline is not None and not io_path(scoped(mirror, name)).is_file():
            continue
        candidate = None
        if candidate_hash is not None:
            raw = read(scoped(root, name))
            if digest(raw) != candidate_hash:
                raise ValueError("retention_candidate_changed")
            candidate = scoped(mirror, "artifacts/candidate-overlay/" + name)
            publish(candidate, raw)
        changes.append((name, baseline, candidate_hash, candidate))
    # Existing V3 capsules bind the actual installation root. Authenticate them
    # with the exact original producer at that root, never at the mirror path.
    # Preserve the actual outer schema and transport reference. The six-field
    # effective map is only an internal view and is never written as raw v2.
    relocated = json.loads(prior_raw)
    relocated["repository_root"] = str(mirror)
    relocated["evidence"] = dict(prior["evidence"])
    # This receipt is preparation evidence only. The old producer prepares one
    # original closure in isolation; the bridge restores the fully authenticated
    # original registry through an explicit, conflict-rejecting union below.
    relocated["evidence"].pop("retained_recipe_archives_v1", None)
    relocated["evidence"]["original_installed_receipt"] = {
        "path": str(args.prior_receipt_path),
        "sha256": args.prior_receipt_sha256,
        "maps_exactly_preserved": True,
        "preparation_only": True,
    }
    relocated_raw = (json.dumps(relocated, sort_keys=True, separators=(",", ":")) + "\n").encode()
    relocated_path = mirror / "artifacts/original-view-receipt.json"
    publish(relocated_path, relocated_raw)
    relocated_view = dict(resolve_product_receipt(
        relocated_raw, expected_root=mirror,
        read_resource=lambda name: read(scoped(mirror, name)),
    ).value)
    if (relocated_view["sources"] != prior["sources"]
            or relocated_view["artifacts"] != prior["artifacts"]):
        raise ValueError("retention_relocated_maps_changed")
    with original_archive_producer(
        root, mirror, inventory, v2=prior["schema"] == "product-validated-builds.v2"
    ) as (producer, producer_pins):
        _registry_from_prior = producer._registry_from_prior
        if _registry_from_prior(root, prior) != registry["registrations"]:
            raise ValueError("retention_prior_registry_validation_changed")
        prepared = producer.prepare_retained_recipe_archive(
            repository_root=mirror,
            prior_receipt_path=relocated_path,
            prior_receipt_sha256=digest(relocated_raw),
            planned_changes=[producer.PlannedRecipeSourceChange(*row) for row in changes],
            staging_root=mirror / "artifacts/prepared-retention",
        )
    preparation_root = mirror / "artifacts/prepared-retention"
    selection_proof = None
    omit_unselected_v2 = False
    if (captured is not None and prepared.changed
            and getattr(args, "selection_database", None) is not None):
        selection_proof = selection_usage_proof(
            root, args.selection_database,
            prepared.archived_graph_hash,  # pyright: ignore[reportArgumentType]
        )
        omit_unselected_v2 = not selection_proof["candidate_v2_selected"]
    new_reference = dict(reference if omit_unselected_v2 else prepared.registry_ref or reference)
    registry_path = scoped(
        preparation_root if prepared.changed and not omit_unselected_v2 else root,
        new_reference["path"]
    )
    new_registry = json.loads(read(registry_path))
    extras = {new_reference["path"]: new_reference["sha256"]}
    installed = {}
    if prepared.changed and not omit_unselected_v2:
        for name, expected in prepared.install_sources.items():
            raw = read(scoped(preparation_root, name))
            if digest(raw) != expected:
                raise ValueError("retention_prepared_resource_changed")
            if args.install_candidates:
                publish(scoped(root, name), raw)
            installed[name] = expected
        new_registry = union_registries(registry, new_registry)
        union_raw = canonical(new_registry)
        union_hash = digest(union_raw)
        new_reference = {"path": PREFIX + "registries/" + union_hash + ".json", "sha256": union_hash}
        publish(scoped(preparation_root, new_reference["path"]), union_raw)
        if args.install_candidates:
            publish(scoped(root, new_reference["path"]), union_raw)
        installed[new_reference["path"]] = union_hash
        extras = dict(installed)
    if captured is not None:
        new_registry, new_reference, extras = merge_v3_capture(
            root, preparation_root, new_registry, installed, captured,
            install_candidates=args.install_candidates,
        )
    for registration in new_registry["registrations"]:
        prefix = PREFIX + registration["directory"] + "/"
        name = prefix + "release.json"
        location = preparation_root if name in installed else root
        raw = read(scoped(location, name))
        if digest(raw) != registration["index_hash"]:
            raise ValueError("retention_union_index_changed")
        extras[name] = registration["index_hash"]
        index = json.loads(raw)
        for original_name, expected in index["all_files"].items():
            name = (
                prefix + "root/" + original_name
                if original_name in index["stored_files"]
                else original_name
            )
            location = preparation_root if name in installed else root
            if digest(read(scoped(location, name))) != expected:
                raise ValueError("retention_union_resource_changed")
            if name not in installed and prior["sources"].get(name) != expected:
                raise ValueError("retention_union_resource_not_bound_to_prior")
            extras[name] = expected
    if (
        read(args.prior_receipt_path) != prior_raw
        or read(root / "data/product-local/installed-release-receipt.json") != pointer_raw
    ):
        raise ValueError("retention_prior_changed_during_prepare")
    final_prior = resolve_product_receipt(
        prior_raw, expected_root=root, expected_sha256=args.prior_receipt_sha256,
        read_resource=lambda name: read(scoped(root, name)),
    )
    if (final_prior.value != resolved_prior.value
            or final_prior.transport != resolved_prior.transport):
        raise ValueError("retention_prior_transport_changed")
    verify_v3_capture(root, captured)
    if (selected_v3_coverage is not None and selected_v3_retention_proof(
            root, args.selection_database, registry, captured,
    ) != selected_v3_coverage):
        raise ValueError("retention_selected_v3_changed_during_prepare")
    if _registry_from_prior(root, prior) != registry["registrations"]:
        raise ValueError("retention_prior_registry_validation_changed")
    for name, expected in producer_pins.items():
        if digest(read(scoped(root, name))) != expected:
            raise ValueError("retention_current_producer_changed")
    if (selection_proof is not None and selection_usage_proof(
            root, args.selection_database,
            prepared.archived_graph_hash,  # pyright: ignore[reportArgumentType]
    ) != selection_proof):
        raise ValueError("retention_selection_changed_during_prepare")
    seal = {
        "schema_version": "product-original-source-seal.v1",
        "prior_receipt_sha256": args.prior_receipt_sha256,
        "original_root": str(mirror),
        "sources": original_sources,
        "source_count": len(original_sources),
        "unavailable_not_substituted": unavailable,
        "preparation_only": True,
    }
    seal_raw = (json.dumps(seal, sort_keys=True) + "\n").encode()
    seal_path = stage / "original-view-source-seal.json"
    publish(seal_path, seal_raw)
    report = {
        "schema_version": "product-retention-preparation.v1",
        "passed": True,
        "preparation_only": not args.install_candidates,
        "authenticated_current_producer_sources": producer_pins,
        "prior_receipt": {
            "path": str(args.prior_receipt_path),
            "sha256": args.prior_receipt_sha256,
        },
        "relocated_receipt": {
            "path": str(relocated_path),
            "sha256": digest(relocated_raw),
            "maps_exactly_preserved": True,
        },
        "archived_graph_hash": prepared.archived_graph_hash,
        "unused_v2_archive_omission": None if selection_proof is None else {
            "omitted": omit_unselected_v2, "proof": selection_proof,
            "captured_v3_preparation_sha256":
                captured["sha256"],  # pyright: ignore[reportOptionalSubscript]
            "prior_receipt_sha256": args.prior_receipt_sha256,
        },
        "prior_archive_count": len(registry["registrations"]),
        "prior_registry_validation": {
            "mode": "original_producer_actual_installation_root.v1",
            "registry": reference,
            "every_original_reverified": True,
            "relocation_only_preparation_evidence": True,
            "source_and_artifact_maps_unchanged": relocated_view["sources"] == prior["sources"]
            and relocated_view["artifacts"] == prior["artifacts"],
            "all_original_registrations_preserved": all(
                registry_rows(new_registry).get(key) == row
                for key, row in registry_rows(registry).items()
            ),
        },
        "archive_count": len(new_registry["registrations"]),
        "selected_v3_retention_coverage": selected_v3_coverage,
        "original_source_seal": {"path": str(seal_path), "sha256": digest(seal_raw)},
        "retained_recipe_archives_v1": {"registry": new_reference},
        "captured_v3_preparation": None if captured is None else {
            "path": str(captured["path"]), "sha256": captured["sha256"],
            "source_root": str(captured["root"]), "registry": captured["registry_ref"],
            "source_count": len(captured["payloads"]), "every_original_reverified": True,
            "capture_prior_receipt_sha256": captured["capture_prior_receipt_sha256"],
            "older_authenticated_capture": captured["older_authenticated_capture"],
            "explicit_captures": [{"path": str(member["path"]), "sha256": member["sha256"],
                                   "graph_hash": member["graph_hash"], "directory": member["capture_directory"],
                                   "capture_prior_receipt_sha256": member["capture_prior_receipt_sha256"]}
                                  for member in captured.get("members", [captured])],
        },
        "additional_sources": extras,
        "candidate_sources": installed,
        "unavailable_prior_sources_not_substituted": unavailable,
        "current_source_overwrites": 0,
        "pointer_writes": 0,
        "builds": 0,
        "migrations": 0,
        "model_submissions": 0,
    }
    publish(
        stage / "retained-recipe-preparation.json",
        (json.dumps(report, sort_keys=True) + "\n").encode(),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repository-root", type=Path, required=True)
    parser.add_argument("--prior-receipt-path", type=Path, required=True)
    parser.add_argument("--prior-receipt-sha256", required=True)
    parser.add_argument("--source-inventory", type=Path, required=True)
    parser.add_argument("--output-directory", type=Path, required=True)
    parser.add_argument("--original-source-root", type=Path, action="append", default=[])
    parser.add_argument("--install-candidates", action="store_true")
    parser.add_argument("--captured-v3-preparation", type=Path)
    parser.add_argument("--captured-v3-preparation-sha256")
    parser.add_argument("--captured-v3-source-root", type=Path)
    parser.add_argument("--selection-database", type=Path)
    prepare(parser.parse_args())
