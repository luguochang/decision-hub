"""Exact release-derived resource authority and bounded frozen data reader.

Uninstalled business candidate. Current runtime has no frozen-resource seam;
this module does not monkeypatch filesystem functions or execute bundle code.
The normal registered runtime must explicitly wire the frozen reader contract.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3
from types import MappingProxyType
from typing import Mapping
from uuid import uuid4

from sqlalchemy.orm import Session

from packages.kernel.decision_hub_kernel.application import research_graph_history_versions as history
from packages.kernel.decision_hub_kernel.application import research_graph_recipe_v3 as recipe_v3
from packages.kernel.decision_hub_kernel.application import research_graph_recipe as recipe_v2
from packages.kernel.decision_hub_kernel.application.product_release_provenance import resolve_product_receipt
from packages.kernel.decision_hub_kernel.application.research_graph_binding import _ReadSourceGuard


def canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8")


@dataclass(frozen=True)
class SourceFile:
    relative_ref: str
    expected_sha256: str


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class ResourceBounds:
    max_resources: int
    max_resource_bytes: int
    max_total_bytes: int

    def __post_init__(self):
        if any(type(v) is not int or v < 1 for v in vars(self).values()):
            raise ValueError("publication_resource_explicit_bounds_required")


@dataclass(frozen=True)
class FrozenResource:
    namespace: str
    logical_ref: str
    physical_ref: str
    sha256: str
    bytes: int
    purpose: str  # .py attestations never enter data or code execution loaders.


@dataclass(frozen=True)
class AuthenticatedResourceClosure:
    nonce: str
    repository_root: str
    run_id: str
    receipt_ref: str
    receipt_sha256: str
    registry_ref: str
    registry_sha256: str
    selected_directory: str
    selected_index_sha256: str
    entries: tuple[FrozenResource, ...]
    closure_sha256: str
    mode: str = "retained-installation"
    active_binding_json: str | None = None

    def source_files(self) -> tuple[SourceFile, ...]:
        unique = {}
        for item in self.entries:
            previous = unique.setdefault(item.physical_ref, item.sha256)
            if previous != item.sha256:
                raise ValueError("publication_resource_physical_identity_conflict")
        return tuple(SourceFile(path, digest) for path, digest in sorted(unique.items()))


class FrozenPublicationResourceReader:
    """Only authority-issued exact copies; data misses never open Root files."""
    CONTRACT = "publication-frozen-data-resources.v1"

    def __init__(self, closure: AuthenticatedResourceClosure,
                 entries: Mapping[tuple[str, str], tuple[FrozenResource, bytes]]):
        self.closure = closure
        self._entries = MappingProxyType(dict(entries))
        self.requests: list[tuple[str, str, str]] = []

    def read_data(self, namespace: str, logical_ref: str) -> bytes:
        item = self._entries.get((namespace, logical_ref))
        if item is None:
            raise ValueError("publication_frozen_resource_missing")
        description, raw = item
        if description.purpose != "data_resource":
            raise ValueError("publication_frozen_code_as_data_forbidden")
        if len(raw) != description.bytes or sha(raw) != description.sha256:
            raise ValueError("publication_frozen_resource_bytes_changed")
        self.requests.append((namespace, logical_ref, description.sha256))
        return raw

    def attest_source(self, namespace: str, logical_ref: str) -> tuple[str, int]:
        item = self._entries.get((namespace, logical_ref))
        if item is None or item[0].purpose != "source_attestation":
            raise ValueError("publication_frozen_source_attestation_missing")
        description, raw = item
        if len(raw) != description.bytes or sha(raw) != description.sha256:
            raise ValueError("publication_frozen_resource_bytes_changed")
        # Only digest/length are exported for source attestations. Normal
        # registered code must still be loaded/guarded from installed Root.
        return description.sha256, description.bytes

    def require_registered_contract(self, reader_module) -> None:
        function = getattr(reader_module, "consume_frozen_publication_resources_in_session", None)
        if (getattr(reader_module, "FROZEN_PUBLICATION_RESOURCE_CONTRACT", None) != self.CONTRACT
                or not callable(function)):
            raise ValueError("publication_registered_frozen_resource_seam_unavailable")
        # Merely finding the seam does not grant publication authority. The
        # normal product guard must pin this module and its code identity.


class OriginalPublicationResourceAuthority:
    """Issuer accepts normal process binding, not user-provided source lists."""
    def __init__(self, *, trusted_root: Path, bounds: ResourceBounds):
        self.root = trusted_root.absolute()
        self.bounds = bounds
        if self.root != history._CURRENT_ROOT.absolute():
            raise ValueError("publication_resource_runtime_root_changed")
        self._issued: dict[str, AuthenticatedResourceClosure] = {}

    @staticmethod
    def _snapshot(session: Session):
        connection = session.connection()
        native = connection.connection.driver_connection
        if (not isinstance(native, sqlite3.Connection) or not native.in_transaction
                or native.execute("PRAGMA query_only").fetchone() != (1,)
                or session.new or session.dirty or session.deleted):
            raise ValueError("publication_resource_clean_ro_snapshot_required")
        return (connection, native, session.get_transaction(), session.get_nested_transaction(), native.total_changes)

    def resolve(self, session: Session, run_id: str, *, receipt_ref: str,
                receipt_sha256: str) -> AuthenticatedResourceClosure:
        """Resolve all source/resource identities in one borrowed RO snapshot.

        Existing V3 archival size/runtime/installation gates run unchanged.
        Logical Root identities are never relocated to a staging directory.
        """
        entry = self._snapshot(session)
        binding = history._REGISTRY_BINDING
        if (binding is None or binding.receipt_hash != receipt_sha256
                or binding.receipt_path.absolute() != self.root / receipt_ref):
            raise ValueError("publication_resource_normal_registry_binding_required")
        raw_receipt = history._managed_read(receipt_ref)
        if sha(raw_receipt) != receipt_sha256:
            raise ValueError("publication_resource_receipt_changed")
        resolved = resolve_product_receipt(raw_receipt, expected_root=self.root,
            read_resource=history._managed_read, expected_sha256=receipt_sha256)
        installed = recipe_v3._installation_original()
        if installed.receipt.path != receipt_ref or installed.receipt.sha256 != receipt_sha256:
            raise ValueError("publication_resource_normal_v3_installation_binding_required")
        history._registry_registrations(binding, force_full=True)
        registration = history._original_recipe_registration(session, run_id)
        active = None
        if registration is None:
            # Current is an explicit installation descriptor, never a made-up
            # retained index or a fallback to the latest selection.
            selection = recipe_v3._read_graph_recipe_selection_v3_original(session, run_id)
            if (selection is None or selection.receipt.installation_receipt != installed.receipt
                    or selection.receipt.installed_pointer != installed.pointer
                    or selection.receipt.dependency_hash != installed.dependency_hash
                    or selection.receipt.manifest != installed.manifest):
                raise ValueError("publication_resource_exact_current_installation_required")
            active = canonical({"schema_version":"publication-current-installation-descriptor.v1",
                "selection_ref":selection.reference.model_dump(mode="json"),
                "selection":selection.receipt.model_dump(mode="json"),
                "installation_receipt":installed.receipt.model_dump(mode="json"),
                "installed_pointer":installed.pointer.model_dump(mode="json"),
                "dependency_hash":installed.dependency_hash,
                "manifest":installed.manifest.model_dump(mode="json")}).decode()
        else:
            index, payloads, _code_root = history._verified_release_uncached(registration)
            archive = "packages/kernel/research_recipe_versions/" + registration.directory + "/"
        root_refs = {receipt_ref: receipt_sha256, binding.registry_path: binding.registry_hash,
                     installed.pointer.path:installed.pointer.sha256, **dict(resolved.transport)}
        for manifest in (recipe_v2.graph_recipe_manifest_v2(), recipe_v3.graph_recipe_manifest_v3()):
            for value in (*manifest.source_files, *manifest.schema_files):
                previous = root_refs.setdefault(value.path, value.payload_hash)
                if previous != value.payload_hash:
                    raise ValueError("publication_resource_current_manifest_conflict")
            if hasattr(manifest, "registration"):
                root_refs[manifest.registration.path] = manifest.registration.sha256
        guard = _ReadSourceGuard.capture()
        if guard is None or not guard.matches():
            raise ValueError("publication_resource_normal_source_guard_failed")
        for ref, digest in guard.files:
            previous = root_refs.setdefault(ref, digest)
            if previous != digest:
                raise ValueError("publication_resource_current_guard_conflict")
        specs: list[tuple[str, str, str, str]] = [
            ("current-root", ref, ref, digest) for ref, digest in sorted(root_refs.items())]
        if registration is not None:
            specs.append(("selected-installation", "release.json", archive + "release.json", registration.index_hash))
            stored = set(index["stored_files"])
            for ref, expected in sorted(index["all_files"].items()):
                if sha(payloads[ref]) != expected:
                    raise ValueError("publication_resource_selected_payload_changed")
                physical = archive + "root/" + ref if ref in stored else ref
                specs.append(("selected-installation", ref, physical, expected))
        if len(specs) > self.bounds.max_resources:
            raise ValueError("publication_resource_count_bound")
        entries, unique_bytes, total = [], {}, 0
        for namespace, logical, physical, expected in specs:
            # Existing managed reader enforces Root-relative paths/reparse
            # denial; this resolver never reads a supplied fallback directory.
            raw = history._managed_read(physical)
            if sha(raw) != expected or len(raw) > self.bounds.max_resource_bytes:
                raise ValueError("publication_resource_bytes_or_file_bound")
            if physical not in unique_bytes:
                unique_bytes[physical] = (expected, len(raw))
                total += len(raw)
                if total > self.bounds.max_total_bytes:
                    raise ValueError("publication_resource_total_bound")
            elif unique_bytes[physical] != (expected, len(raw)):
                raise ValueError("publication_resource_physical_identity_conflict")
            purpose = "source_attestation" if logical.endswith(".py") else "data_resource"
            entries.append(FrozenResource(namespace, logical, physical, expected, len(raw), purpose))
        for _namespace, _logical, physical, expected in specs:
            if sha(history._managed_read(physical)) != expected:
                raise ValueError("publication_resource_original_exit_changed")
        if (history._original_recipe_registration(session, run_id) != registration
                or self._snapshot(session) != entry or not guard.matches()
                or history._REGISTRY_BINDING is not binding
                or recipe_v3._installation_original() != installed):
            raise ValueError("publication_resource_snapshot_or_source_exit_changed")
        if active is not None:
            exit_selection = recipe_v3._read_graph_recipe_selection_v3_original(session,run_id)
            if exit_selection != selection:
                raise ValueError("publication_resource_current_selection_exit_changed")
        directory = registration.directory if registration is not None else installed.dependency_hash
        index_hash = registration.index_hash if registration is not None else sha(active.encode())
        body = {"root": str(self.root), "run_id": run_id, "receipt_ref": receipt_ref,
            "receipt_sha256": receipt_sha256, "registry_ref": binding.registry_path,
            "registry_sha256": binding.registry_hash, "selected_directory": directory,
            "selected_index_sha256": index_hash, "mode":"current-installation" if active is not None else "retained-installation",
            "active_binding_json":active,
            "entries": [vars(item) for item in entries]}
        closure = AuthenticatedResourceClosure(uuid4().hex, str(self.root), run_id,
            receipt_ref, receipt_sha256, binding.registry_path, binding.registry_hash,
            directory, index_hash, tuple(entries), sha(canonical(body)),
            "current-installation" if active is not None else "retained-installation",active)
        self._issued[closure.nonce] = closure
        return closure

    def authorize_frozen(self, closure: AuthenticatedResourceClosure,
                         captured_sources: list[dict]) -> FrozenPublicationResourceReader:
        if self._issued.get(closure.nonce) is not closure:
            raise ValueError("publication_resource_issuer_identity_changed")
        required = {item.physical_ref: item for item in closure.entries}
        actual = {}
        total = 0
        for source in captured_sources:
            if set(source) != {"relative_ref", "sha256", "bytes", "base64"}:
                raise ValueError("publication_resource_captured_fields_changed")
            ref = source["relative_ref"]
            expected = required.get(ref)
            if expected is None or ref in actual:
                raise ValueError("publication_resource_captured_set_changed")
            if (type(source["bytes"]) is not int or source["bytes"] != expected.bytes
                    or source["bytes"] > self.bounds.max_resource_bytes
                    or source["sha256"] != expected.sha256):
                raise ValueError("publication_resource_captured_identity_changed")
            raw = base64.b64decode(source["base64"], validate=True)
            if len(raw) != expected.bytes or sha(raw) != expected.sha256:
                raise ValueError("publication_resource_captured_bytes_changed")
            total += len(raw)
            if total > self.bounds.max_total_bytes:
                raise ValueError("publication_resource_total_bound")
            actual[ref] = raw
        if set(actual) != set(required):
            raise ValueError("publication_resource_captured_set_changed")
        return FrozenPublicationResourceReader(closure,
            {(item.namespace, item.logical_ref): (item, actual[item.physical_ref]) for item in closure.entries})

    def read_normal_source(self, closure: AuthenticatedResourceClosure,
                           namespace: str, logical_ref: str) -> bytes:
        """Fresh normal registered source, never source bytes from a material.

        Only the issuer's exact release-derived object can request a code
        attestation file. Future historical loading may compile these normal
        installed bytes; the frozen data API cannot return executable source.
        This method alone does not authorize a frozen publication replay.
        """
        if self._issued.get(closure.nonce) is not closure:
            raise ValueError("publication_resource_issuer_identity_changed")
        binding = history._REGISTRY_BINDING
        if (binding is None or binding.receipt_hash != closure.receipt_sha256
                or binding.registry_hash != closure.registry_sha256
                or binding.registry_path != closure.registry_ref
                or binding.receipt_path.absolute() != self.root / closure.receipt_ref):
            raise ValueError("publication_resource_normal_source_binding_changed")
        matches = [item for item in closure.entries
            if item.namespace == namespace and item.logical_ref == logical_ref]
        if len(matches) != 1 or matches[0].purpose != "source_attestation":
            raise ValueError("publication_resource_normal_source_reference_invalid")
        item = matches[0]
        raw = history._managed_read(item.physical_ref)
        if len(raw) != item.bytes or sha(raw) != item.sha256:
            raise ValueError("publication_resource_normal_source_bytes_changed")
        return raw
