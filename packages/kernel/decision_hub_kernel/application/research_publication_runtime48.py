"""Managed original capture, frozen replay, issuer, and durable report worker.

Only normal registered installed sources may execute. Material contains native
rows and resource copies, never an executable source authority. Current and
retained installations have distinct descriptors with the same strict bounds.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from contextlib import contextmanager, nullcontext
from datetime import datetime
import email
import hashlib
import importlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
from types import ModuleType
from uuid import uuid4

from sqlalchemy import inspect

from ..persistence.db import Database, utcnow
from ..persistence.publication_dependency_native import Limits, NativeCollector, canonical, sha
from ..persistence.frozen_publication_material import authenticated_material_session, verify_material_file
from ..persistence.research_source_snapshot import publication_source_snapshot_read_scope
from ..ports.research_source_snapshot import SOURCE_SNAPSHOT_READ_ABI
from . import research_graph_history_versions as normal_history
from . import research_graph_recipe_v3 as normal_recipe
from .research_graph_binding import _ReadSourceGuard
from .research_publication_resources import OriginalPublicationResourceAuthority, ResourceBounds
from .research_publication_resource_stage import OwnedPublicationResourceStage, _owned_parent
from .research_publication_frozen_io48 import FrozenConsumptionIO, InterpreterAlias
from .research_publication_frozen_reader import (
    OriginalPublicationRead, PreparedFrozenPublication, read_registered_original,
    read_registered_original_v2, frozen_bundle_from_verified_read,
)
from .research_publication_bundle_lifecycle import BundleArchive
from .research_publication_jobs48 import DurablePublicationLifecycle, PublicationBundleWorker
from .research_publication_execution import (
    PublicationExecutionCoordinator, active_execution, checkpoint,
)

RESOURCE_BOUNDS = ResourceBounds(2048, 2*1024*1024, 32*1024*1024)
# Native SQL accounting and serialized frozen material are separate from
# the existing 2 MiB file / 32 MiB resource authority limits. The measured
# original has 81,381,598 native bytes and 130,983,594 serialized bytes.
# These new server-owned bounds reject excess; they never truncate evidence.
NATIVE_LIMITS = Limits(4000,4000,128*1024*1024,2*1024*1024,32*1024*1024)
MATERIAL_BOUND = 192*1024*1024
BUNDLE_BOUND = 16*1024*1024
_HISTORY = "packages.kernel.decision_hub_kernel.application.research_graph_history_versions"
_QUALITY = "packages.kernel.decision_hub_kernel.application.research_quality_view"
_CONTEXT = "packages.kernel.decision_hub_kernel.application.research_context_selection_versions"
_RECIPE = "packages.kernel.decision_hub_kernel.application.research_graph_recipe_v3"
_DB = "packages.kernel.decision_hub_kernel.persistence.db"
_SOURCE_SCOPE = "packages.kernel.decision_hub_kernel.persistence.research_source_snapshot"
_SOURCE_PORT = "packages.kernel.decision_hub_kernel.ports.research_source_snapshot"
_BINDING = "packages.kernel.decision_hub_kernel.application.research_graph_binding"
_RUNTIME_MODULES = (
    "pydantic._internal._dataclasses", "encodings.utf_16_be",
    "concurrent.futures.thread", "statistics",
)


class _ExecutionNativeCollector(NativeCollector):
    """Pure checkpoints on the original thread; never renew from a read."""
    def _before(self, *args):
        checkpoint("normal_capture")
        return super()._before(*args)

    def _charge(self, value):
        checkpoint("native_material")
        return super()._charge(value)

    def collect_sources(self, root, files):
        for spec in files:
            checkpoint("source_collection")
            super().collect_sources(root, (spec,))


def _current_source_snapshot_abi(authority, closure):
    """Installed source qualification, never a user/env permission toggle."""
    if authority._issued.get(closure.nonce) is not closure:
        raise ValueError("publication_resource_issuer_identity_changed")
    if closure.mode != "current-installation":
        return None
    body = json.loads(closure.active_binding_json)
    manifest = body["manifest"]
    declared = {file["path"]: file["payload_hash"] for file in manifest["source_files"]}
    for name in (_SOURCE_SCOPE, _SOURCE_PORT, _BINDING):
        path = name.replace(".", "/") + ".py"
        selected = [entry for entry in closure.entries
            if entry.namespace == "current-root" and entry.logical_ref == path]
        if (len(selected) != 1 or path not in declared
                or selected[0].sha256 != declared[path]):
            return None
        authority.read_normal_source(closure, "current-root", path)
    installed_abi=getattr(importlib.import_module(_SOURCE_SCOPE), "SOURCE_SNAPSHOT_READ_ABI", None)
    if (type(SOURCE_SNAPSHOT_READ_ABI) is not str
            or SOURCE_SNAPSHOT_READ_ABI != "publication-source-snapshot-read.v2"
            or type(installed_abi) is not str or installed_abi != SOURCE_SNAPSHOT_READ_ABI):
        return None
    return SOURCE_SNAPSHOT_READ_ABI


def exact_file(path, expected_sha=None):
    raw=Path(path).read_bytes()
    if expected_sha is not None and sha(raw)!=expected_sha:
        raise ValueError("publication_normal_resource_changed")
    return {"sha256":sha(raw),"bytes":len(raw),"present":True}


class ServerRuntimeAttestation:
    """Explicit Windows uv runtime contract; no request path or version input."""
    def __init__(self,root: Path, versions: dict):
        base=Path(sys._base_executable).absolute()
        logical=base.parent
        target=logical.resolve(strict=True)
        if (base.name!="python.exe" or logical.name!="cpython-3.12-windows-x86_64-none"
                or logical.parent.name!="uv-python" or versions.get("python")!=sys.version
                or versions.get("sqlite")!=sqlite3.sqlite_version):
            raise ValueError("publication_supported_server_runtime_required")
        self.interpreter=InterpreterAlias(logical,target,sha((target/"python.exe").read_bytes()),sys.version)
        self.entries={}
        packages={"pydantic":"pydantic","pydantic-core":"pydantic_core",
            "jsonschema":"jsonschema","referencing":"referencing",
            "SQLAlchemy":"sqlalchemy","PyYAML":"pyyaml"}
        if set(versions)!=set(packages)|{"python","sqlite"}:
            raise ValueError("publication_exact_runtime_version_inventory_required")
        for name,directory in packages.items():
            version=versions[name]
            if type(version) is not str or not re.fullmatch(r"[a-zA-Z0-9_.+!-]+",version):
                raise ValueError("publication_runtime_version_invalid")
            path=root/".venv/Lib/site-packages"/(directory+"-"+version+".dist-info")/"METADATA"
            self.interpreter.require_path(path)
            raw=path.read_bytes(); metadata=email.message_from_bytes(raw)
            if (metadata["Name"].lower().replace("-","_")!=name.lower().replace("-","_")
                    or metadata["Version"]!=version):
                raise ValueError("publication_exact_runtime_metadata_changed")
            self.entries[str(path)]={**exact_file(path),"kind":"distribution_metadata",
                "name":name,"version":version}
        path=logical/"python312.zip"
        self.interpreter.require_path(path,allow_absent=True)
        self.entries[str(path)]={"present":path.exists(),"bytes":path.stat().st_size if path.exists() else 0,
            "sha256":sha(path.read_bytes()) if path.exists() else None,"kind":"interpreter_search_zip"}
        self.runtime_code={}
        sources=[root/".venv/Lib/site-packages/pydantic/_internal/_dataclasses.py",
            logical/"Lib/encodings/utf_16_be.py",logical/"Lib/concurrent/futures/thread.py",
            logical/"Lib/statistics.py"]
        for name,path in zip(_RUNTIME_MODULES,sources,strict=True):
            actual=self.interpreter.require_path(path)
            module=importlib.import_module(name)
            if Path(module.__file__).resolve(strict=True)!=actual.resolve(strict=True):
                raise ValueError("publication_exact_normal_runtime_module_changed")
            self.runtime_code[str(path)]=exact_file(actual)
            cache=path.parent/"__pycache__"/(path.stem+".cpython-312.pyc")
            actual_cache=self.interpreter.require_path(cache,allow_absent=True)
            # A bytecode cache is not a business original. Cold servers may
            # have no cache. Presence and whole bytes are fixed for this scope,
            # while the normal runtime's source is always authenticated.
            self.runtime_code[str(cache)]=(exact_file(actual_cache) if actual_cache.exists()
                else {"sha256":None,"bytes":0,"present":False})
        self.require_unchanged()

    def require_unchanged(self):
        self.interpreter.require_unchanged()
        for path,item in {**self.entries,**self.runtime_code}.items():
            actual=self.interpreter.require_path(path,allow_absent=item["present"] is False)
            if actual.exists()!=item["present"]:
                raise ValueError("publication_runtime_presence_changed")
            if item["present"] and exact_file(actual)!= {k:item[k] for k in ("sha256","bytes","present")}:
                raise ValueError("publication_runtime_whole_bytes_changed")

    def io_files(self):
        result={p:{k:v[k] for k in ("sha256","bytes","present")} for p,v in self.entries.items()}
        result.update(self.runtime_code)
        exe=self.interpreter.resolved_root/"python.exe"
        result[str(exe)]=exact_file(exe,self.interpreter.executable_sha256)
        for path,item in list(result.items()):
            actual=str(self.interpreter.require_path(path,allow_absent=item["present"] is False))
            if actual!=path:
                result[actual]=dict(item)
        return result


class FrozenDescriptor:
    def __init__(self,authority,closure,resources):
        self.authority,self.closure,self.resources=authority,closure,resources
        self.logical_root=authority.root
        self.scope_nonce=uuid4().hex
        self.mode=closure.mode
        self.selected_root=None; self.io=None; self.loader=None; self.shared={}

    def current_authorization_read(self,relative,original_reader):
        index="packages/kernel/research_recipe_versions/"+self.closure.selected_directory+"/release.json"
        if self.mode=="retained-installation" and relative==index:
            raw=self.resources.read_data("selected-installation","release.json")
            if sha(raw)!=self.closure.selected_index_sha256:
                raise ValueError("publication_selected_frozen_index_changed")
            return raw
        return original_reader() if self.io is None else self.io.read_authorization(
            self.logical_root/relative,original_reader)

    def release_bytes(self,registration):
        if (self.mode!="retained-installation" or registration.directory!=self.closure.selected_directory
                or registration.index_hash!=self.closure.selected_index_sha256):
            raise ValueError("publication_exact_selected_installation_changed")
        return self.resources.read_data("selected-installation","release.json")

    def selected_bytes(self,name):
        if self.mode!="retained-installation":
            raise ValueError("publication_current_is_not_retained_index")
        return (self.authority.read_normal_source(self.closure,"selected-installation",name)
            if name.endswith(".py") else self.resources.read_data("selected-installation",name))

    def current_bytes(self,name):
        if self.mode!="current-installation":
            raise ValueError("publication_current_descriptor_not_selected")
        return (self.authority.read_normal_source(self.closure,"current-root",name)
            if name.endswith(".py") else self.resources.read_data("current-root",name))

    def shared_original(self,name):
        if name==_DB:
            return importlib.import_module(name)
        if name!=_CONTEXT:
            raise ValueError("publication_unregistered_shared_module")
        if name not in self.shared:
            self.shared[name]=self.loader.load_shared_context(name)
        return self.shared[name]


def registered_host(authority,closure,descriptor):
    if getattr(normal_history,"FROZEN_PUBLICATION_HOST_CONTRACT",None)!="publication-frozen-host.v1":
        raise ValueError("publication_registered_frozen_host_not_installed")
    if (closure.mode=="current-installation" and
            getattr(normal_recipe,"FROZEN_PUBLICATION_CURRENT_CONTRACT",None)!="publication-current-installation.v1"):
        raise ValueError("publication_registered_current_descriptor_not_installed")
    raw=authority.read_normal_source(closure,"current-root",_HISTORY.replace(".","/")+".py")
    alias="_decision_hub_frozen_host_"+descriptor.scope_nonce
    if alias in sys.modules:
        raise ValueError("publication_fresh_host_scope_required")
    host=ModuleType(alias); host.__file__=str(authority.root/(_HISTORY.replace(".","/")+".py"))
    host.__package__="packages.kernel.decision_hub_kernel.application"
    host.__dict__["_FROZEN_DESCRIPTOR"]=descriptor
    sys.modules[alias]=host
    try:
        exec(compile(raw,host.__file__,"exec"),host.__dict__)
        host.configure_retained_recipe_registry_from_validated_release(
            receipt_path=authority.root/closure.receipt_ref,receipt_sha256=closure.receipt_sha256)
    except BaseException:
        sys.modules.pop(alias,None)
        raise
    return host


def _current_loader_type(host,descriptor):
    """Scope current authorization-dependent leaves to the registered host.

    Bytes remain current managed source authority. Persisted original code is
    still loaded only by the host's exact registered retained installation.
    ORM/contract leaves retain normal shared identity, avoiding duplicate Base.
    """
    prefix="packages.kernel.decision_hub_kernel.application."
    private_names={_QUALITY,_CONTEXT,_RECIPE}|{
        prefix+name for name in (
            "research_graph_binding","research_graph_recipe","research_graph_dispatch","commit",
            "research_recipe_read_scope","research_provider_usage","research_quality_sidecar",
            "research_context_selection","research_context_selection_v4",
        )}
    namespaces={"packages.kernel.decision_hub_kernel",
        "packages.kernel.decision_hub_kernel.application","packages.kernel.decision_hub_kernel.persistence",
        "packages.kernel.decision_hub_kernel.decision","packages.kernel.decision_hub_kernel.ports"}
    contracts="packages.contracts_py.decision_hub_contracts"
    # Only current DTO/validator modules crossing normal original-reader ports.
    # The host's inner retained release keeps its own original private contracts.
    shared_contracts={contracts}|{contracts+"."+name for name in (
        "models","generated","binding_contract_base","policy_contract_base",
        "generated.provider_input","generated.research_context_execution",
        "generated.research_context_selection_v3","generated.research_context_selection_v4",
        "generated.research_policy",
    )}
    class CurrentLoader(host._PrivateRelease):
        def load(self,name):
            if name==_HISTORY:
                parent,_,child=name.rpartition(".")
                setattr(super().load(parent),child,host)
                return host
            if descriptor.mode=="retained-installation" and name in shared_contracts:
                relative=self.paths.get(name)
                if relative is None or relative not in self.payloads:
                    raise ValueError("publication_current_contract_source_missing")
                module=importlib.import_module(name)
                if Path(module.__file__).read_bytes()!=self.payloads[relative]:
                    raise ValueError("publication_current_contract_source_changed")
                parent,_,child=name.rpartition(".")
                parent_module=(self.load(parent) if parent in shared_contracts else super().load(parent))
                setattr(parent_module,child,module)
                return module
            if (descriptor.mode=="retained-installation"
                    and name.startswith("packages.kernel.decision_hub_kernel.")
                    and name not in private_names|namespaces):
                module=importlib.import_module(name)
                parent,_,child=name.rpartition(".")
                setattr(super().load(parent),child,module)
                return module
            return super().load(name)
        def load_shared_context(self,name):
            return super().load(name)
    return CurrentLoader


def frozen_replay(authority,closure,resources,capture,expected,stage_parent):
    """One complete frozen consume; no live SQL or business data supplement."""
    guard=_ReadSourceGuard.capture()
    if guard is None or not guard.matches():
        raise ValueError("publication_normal_source_guard_failed")
    descriptor=FrozenDescriptor(authority,closure,resources)
    manifest=(json.loads(closure.active_binding_json)["manifest"] if closure.mode=="current-installation"
        else json.loads(resources.read_data("selected-installation","release.json"))["graph_recipe_manifest"])
    runtime=ServerRuntimeAttestation(authority.root,manifest["runtime_versions"])
    host=None;loader=None
    try:
        stage_manager=OwnedPublicationResourceStage(parent=stage_parent,authority=authority,resources=resources,
                bounds=RESOURCE_BOUNDS)
        with stage_manager as staged:
            descriptor.selected_root=staged.selected_root
            host=registered_host(authority,closure,descriptor)
            payloads={item.logical_ref:authority.read_normal_source(closure,item.namespace,item.logical_ref)
                for item in closure.entries if item.namespace=="current-root" and item.purpose=="source_attestation"}
            registration=host._Registration("frozen_current_"+descriptor.scope_nonce,"0"*64,"0"*64,"0"*64)
            CurrentLoader=_current_loader_type(host,descriptor)
            loader=CurrentLoader(registration,payloads,staged.current_root,v3=True)
            # Current model modules use their own normal db.py / Base. A
            # shared current Base would register the same auxiliary tables
            # twice when private quality imports its complete ORM closure.
            loader.shared_modules=frozenset()
            descriptor.loader=loader
            if descriptor.mode=="current-installation":
                current_recipe=loader.load(_RECIPE)
                if getattr(current_recipe,"_FROZEN_PUBLICATION_CURRENT",None) is not descriptor:
                    raise ValueError("publication_current_descriptor_loader_missing")
                current_recipe.configure_graph_recipe_v3_from_validated_release(
                    receipt_path=staged.current_root/closure.receipt_ref,receipt_sha256=closure.receipt_sha256)
            quality=loader.load(_QUALITY)
            root=authority.root;binding=normal_history._REGISTRY_BINDING
            sources={str(root/item.physical_ref):{"sha256":item.sha256,"bytes":item.bytes,"present":True}
                for item in closure.entries if item.purpose=="source_attestation"}
            authorization={str(root/closure.receipt_ref):exact_file(root/closure.receipt_ref,closure.receipt_sha256),
                str(root/binding.registry_path):exact_file(root/binding.registry_path,binding.registry_hash)}
            authorization.update({str(root/ref):exact_file(root/ref,digest) for ref,digest in binding.transport_hashes.items()})
            # Exactly the owned stage is admitted. Every source was obtained
            # from the current normal registration before stage construction.
            stage_files={str(p):{"sha256":digest,"bytes":size,"present":True}
                for p,digest,size in stage_manager.files.values()}
            with authenticated_material_session(stage_parent,capture) as session:
                native=session.connection().connection.driver_connection
                db=Path(native.execute("PRAGMA database_list").fetchone()[2])
                io=FrozenConsumptionIO(root=root,sources=sources,authorization=authorization,
                    staged=stage_files,runtime=runtime.io_files(),native_database=db,interpreter=runtime.interpreter)
                descriptor.io=io
                collector=_ExecutionNativeCollector(session,limits=NATIVE_LIMITS,trace_slot_owned=True)
                with io,collector:
                    release_scope=nullcontext()
                    if descriptor.mode=="retained-installation":
                        selected=host._original_recipe_registration(session,closure.run_id)
                        if (selected is None or selected.directory!=closure.selected_directory
                                or selected.index_hash!=closure.selected_index_sha256):
                            raise ValueError("publication_frozen_selected_installation_changed")
                        verified=host._verified_release_uncached(selected)
                        release_scope=host._verified_release_read_scope(
                            session,closure.run_id,selected,verified)
                    # Reuse only the host's immutable originals within this
                    # physical read. Its uncached entry/exit and fresh native
                    # selection checks remain mandatory; active keeps its path.
                    with release_scope:
                        at=datetime.fromisoformat(json.loads(expected.quality_json)["as_of"].replace("Z","+00:00"))
                        if descriptor.mode=="current-installation":
                            if (_current_source_snapshot_abi(authority,closure)!=SOURCE_SNAPSHOT_READ_ABI
                                    or "source_snapshot_v2" not in capture):
                                raise ValueError("publication_source_snapshot_abi_unsupported")
                            source_scope=loader.load(_SOURCE_SCOPE)
                            binding_reader=loader.load(_BINDING)
                            port=loader.load(_SOURCE_PORT)
                            if source_scope.SOURCE_SNAPSHOT_READ_ABI!=port.SOURCE_SNAPSHOT_READ_ABI:
                                raise ValueError("publication_source_snapshot_abi_unsupported")
                            with source_scope.publication_source_snapshot_read_scope(
                                    session,run_id=closure.run_id,guard_type=binding_reader._ReadSourceGuard,
                                    collector=collector,
                                    declared_sources=tuple((item.logical_ref,item.sha256) for item in closure.entries
                                        if item.namespace=="current-root"),
                                    expected_snapshot=capture["source_snapshot_v2"],
                                    checkpoint=lambda:checkpoint("frozen_replay")) as source_lease:
                                replayed=read_registered_original_v2(session,closure.run_id,
                                    as_of=at,reader_module=quality,source_lease=source_lease)
                        else:
                            replayed=read_registered_original(session,closure.run_id,
                                as_of=at,reader_module=quality)
                actual=collector.snapshot()
            fields=("statement","typed_parameters","result","table","range_statement",
                "range_typed_parameters","range_result","member_identities","empty_range")
            original={q["query_id"]:{k:q[k] for k in fields} for q in capture["queries"]}
            observed={q["query_id"]:{k:q[k] for k in fields} for q in actual["queries"]}
            if original!=observed or actual["unresolved"] or actual["native_changes"] or replayed!=expected:
                raise ValueError("publication_full_frozen_original_changed")
            runtime.require_unchanged()
            if not guard.matches():
                raise ValueError("publication_normal_source_exit_changed")
            audit={"schema_version":"publication-frozen-consumption-audit.v1",
                "python_open_events":io.opens,"denied":io.denied,
                "resource_requests":resources.requests,"runtime":{
                    "entries":runtime.entries,"code":runtime.runtime_code,
                    "interpreter":{k:str(v) if isinstance(v,Path) else v for k,v in vars(runtime.interpreter).items()}},
                "complete_distinct_queries":len(observed),"native_rows":len(actual["rows"]),
                "scope":"python-open/sqlite-connect/native-sql", "os_sandbox":False}
            return replayed,audit,runtime
    finally:
        if host is not None:
            for private in host._LOADED.values():
                private.discard()
            sys.modules.pop(host.__name__,None)
        if loader is not None:
            loader.discard()


class ManagedFrozenPublicationPreparer:
    """Opaque issuer owned by this normal server; no diagnostic reconstruction."""
    def __init__(self,root: Path,stage_parent: Path):
        self.root=root;self.stage_parent=_owned_parent(stage_parent)
        self.authority=OriginalPublicationResourceAuthority(trusted_root=root,bounds=RESOURCE_BOUNDS)
        self._issued={}
        self._retry_permits49={}

    def reader_abi_qualification(self,session,*,run_id: str):
        """RO current source qualification; no retry, model, save or ACK grant."""
        if normal_history._original_recipe_registration(session,run_id) is not None:
            return None
        binding=normal_history._REGISTRY_BINDING
        if binding is None:
            return None
        closure=self.authority.resolve(session,run_id,
            receipt_ref=binding.receipt_path.relative_to(self.root).as_posix(),receipt_sha256=binding.receipt_hash)
        try:
            return _current_source_snapshot_abi(self.authority,closure)
        finally:
            self.authority._issued.pop(closure.nonce,None)

    @contextmanager
    def retry_authority49(self,session,*,run_id: str):
        """Resolve normal complete source authority, without capture or a model.

        This opaque per-call permit never reconstructs a preparation issuer
        and grants no save/ACK/serving right. Source IO stays outside writers.
        """
        from .research_publication_jobs48 import exact_selection
        binding=normal_history._REGISTRY_BINDING
        if binding is None:
            raise ValueError("publication_normal_registry_not_configured")
        closure=self.authority.resolve(session,run_id,
            receipt_ref=binding.receipt_path.relative_to(self.root).as_posix(),receipt_sha256=binding.receipt_hash)
        permit=object()
        self._retry_permits49[permit]=(run_id,binding,closure,exact_selection(session,run_id))
        try:
            self.verify_retry_sources49(permit)
            yield permit
        finally:
            self._retry_permits49.pop(permit,None)
            self.authority._issued.pop(closure.nonce,None)

    def verify_retry_native49(self,session,*,run_id: str,permit):
        from .research_publication_jobs48 import exact_selection
        entry=self._retry_permits49.get(permit)
        if (entry is None or entry[0]!=run_id or normal_history._REGISTRY_BINDING is not entry[1]
                or self.authority._issued.get(entry[2].nonce) is not entry[2]
                or exact_selection(session,run_id)!=entry[3]):
            raise ValueError("publication_retry_normal_authority_changed")

    def verify_retry_sources49(self,permit):
        entry=self._retry_permits49.get(permit)
        if entry is None or normal_history._REGISTRY_BINDING is not entry[1]:
            raise ValueError("publication_retry_normal_authority_changed")
        closure=entry[2]
        if self.authority._issued.get(closure.nonce) is not closure:
            raise ValueError("publication_retry_normal_authority_changed")
        for item in closure.entries:
            raw=normal_history._managed_read(item.physical_ref)
            if len(raw)!=item.bytes or sha(raw)!=item.sha256:
                raise ValueError("publication_retry_normal_source_changed")
        guard=_ReadSourceGuard.capture()
        if guard is None or not guard.matches():
            raise ValueError("publication_retry_normal_source_changed")

    def capture_and_prepare(self,session,*,run_id: str,as_of: datetime):
        checkpoint("resource_resolve")
        # Normalize these four known runtime imports before the frozen IO
        # scope. This uses installed normal modules, never material code;
        # optional cache creation cannot occur during frozen consumption.
        for name in _RUNTIME_MODULES:
            importlib.import_module(name)
        binding=normal_history._REGISTRY_BINDING
        if binding is None:
            raise ValueError("publication_normal_registry_not_configured")
        closure=self.authority.resolve(session,run_id,
            receipt_ref=binding.receipt_path.relative_to(self.root).as_posix(),receipt_sha256=binding.receipt_hash)
        if _current_source_snapshot_abi(self.authority,closure)!=SOURCE_SNAPSHOT_READ_ABI:
            self.authority._issued.pop(closure.nonce,None)
            raise ValueError("publication_source_snapshot_abi_unsupported")
        owned=Path(tempfile.mkdtemp(prefix="publication-job-",dir=self.stage_parent))
        try:
            checkpoint("normal_capture")
            with _ExecutionNativeCollector(session,limits=NATIVE_LIMITS,trace_slot_owned=True) as collector:
                selected=normal_history._original_recipe_registration(session,run_id)
                release_scope=nullcontext()
                if closure.mode=="retained-installation":
                    if (selected is None or selected.directory!=closure.selected_directory
                            or selected.index_hash!=closure.selected_index_sha256):
                        raise ValueError("publication_capture_selected_installation_changed")
                    verified=normal_history._verified_release_uncached(selected)
                    release_scope=normal_history._verified_release_read_scope(
                        session,run_id,selected,verified)
                elif selected is not None:
                    raise ValueError("publication_capture_selected_installation_changed")
                # Only immutable originals are reused in this physical read.
                # The strict fallback can reuse them; supported fast consumers
                # retain their own full verification and all exit checks.
                with release_scope:
                    with publication_source_snapshot_read_scope(session,run_id=run_id,
                            guard_type=_ReadSourceGuard,collector=collector,
                            declared_sources=tuple((item.logical_ref,item.sha256) for item in closure.entries
                                if item.namespace=="current-root"),
                            checkpoint=lambda:checkpoint("normal_capture")) as source_lease:
                        original=read_registered_original_v2(session,run_id,as_of=as_of,
                            source_lease=source_lease)
                        collector.collect_sources(self.root,closure.source_files())
            capture=collector.snapshot()
            capture["source_snapshot_v2"]=source_lease.snapshot.model_dump(mode="json")
            if capture["observed_queries_status"]!="complete" or capture["unresolved"] or capture["native_changes"]:
                raise ValueError("publication_original_dependency_unresolved")
            resources=self.authority.authorize_frozen(closure,capture["sources"])
            checkpoint("frozen_replay")
            replayed,audit,runtime=frozen_replay(self.authority,closure,resources,capture,original,self.stage_parent)
            checkpoint("material_write")
            capture["resource_authority"]=asdict(closure)
            capture["original_quality_json"]=original.quality_json
            capture["original_reader_source_sha256"]=original.reader_source_sha256
            capture["consumption_audit"]=audit
            raw=canonical(capture)
            if len(raw)>MATERIAL_BOUND:
                raise ValueError("publication_explicit_material_bound_exceeded")
            path=owned/"material.json"
            with path.open("xb") as stream:
                stream.write(raw);stream.flush();os.fsync(stream.fileno())
            verify_material_file(path,expected_sha256=sha(raw),expected_bytes=len(raw),max_bytes=MATERIAL_BOUND)
            bundle=frozen_bundle_from_verified_read(original,replayed,material_ref="materials/"+sha(raw)+".json",
                material_sha256=sha(raw),material_bytes=len(raw))
            proof=PreparedFrozenPublication(uuid4().hex,bundle)
            self._issued[proof.nonce]=(proof,path,closure,runtime)
            return proof
        except BaseException:
            self.authority._issued.pop(closure.nonce,None)
            self._cleanup(owned)
            raise

    def verify(self,proof):
        checkpoint("preparation_verify")
        entry=self._issued.get(proof.nonce)
        if entry is None or entry[0] is not proof:
            raise ValueError("publication_bundle_preparation_issuer_changed")
        _,path,closure,runtime=entry
        verify_material_file(path,expected_sha256=proof.value.material_sha256,
            expected_bytes=proof.value.material_bytes,max_bytes=MATERIAL_BOUND)
        for item in closure.entries:
            checkpoint("preparation_verify")
            raw=normal_history._managed_read(item.physical_ref)
            if len(raw)!=item.bytes or sha(raw)!=item.sha256:
                raise ValueError("publication_preparation_normal_authority_changed")
        runtime.require_unchanged()
        guard=_ReadSourceGuard.capture()
        if guard is None or not guard.matches():
            raise ValueError("publication_preparation_source_guard_changed")

    def material_source(self,proof):
        self.verify(proof)
        return self._issued[proof.nonce][1]

    def consume(self,proof):
        self.verify(proof)
        _,path,closure,_=self._issued.pop(proof.nonce)
        self.authority._issued.pop(closure.nonce,None)
        self._cleanup(path.parent)

    def abandon(self,proof):
        entry=self._issued.get(proof.nonce)
        if entry is None or entry[0] is not proof:
            raise ValueError("publication_bundle_preparation_issuer_changed")
        _,path,closure,_=self._issued.pop(proof.nonce)
        self.authority._issued.pop(closure.nonce,None)
        self._cleanup(path.parent)

    def close(self):
        for proof,_,_,_ in tuple(self._issued.values()):
            self.abandon(proof)

    def _cleanup(self,path):
        _owned_parent(self.stage_parent)
        if (path.parent!=self.stage_parent or not path.name.startswith("publication-job-")
                or path.is_symlink() or path.resolve(strict=True).parent!=self.stage_parent):
            raise ValueError("publication_job_cleanup_target_changed")
        shutil.rmtree(path)


@dataclass
class ManagedPublicationBundleService:
    lifecycle: DurablePublicationLifecycle
    worker: PublicationBundleWorker
    execution: PublicationExecutionCoordinator
    def close(self):
        self.execution.close()
        try:
            self.lifecycle.preparer.close()
        finally:
            self.lifecycle.close()


def create_managed_publication_bundle_service(*,database: Database,repository_root: Path):
    root=repository_root.absolute()
    if root!=normal_history._CURRENT_ROOT.absolute() or normal_history._REGISTRY_BINDING is None:
        raise ValueError("publication_service_normal_registered_root_required")
    if (getattr(normal_history,"FROZEN_PUBLICATION_HOST_CONTRACT",None)!="publication-frozen-host.v1"
            or getattr(normal_recipe,"FROZEN_PUBLICATION_CURRENT_CONTRACT",None)!="publication-current-installation.v1"):
        raise ValueError("publication_service_normal_frozen_dispatch_not_installed")
    required={"research_publication_bundle_jobs","research_publication_bundles",
        "research_publication_bundle_confirmations","research_publication_bundle_state_events"}
    if not required<=set(inspect(database.engine).get_table_names()):
        raise ValueError("publication_service_migration_0091_required")
    # The data stage intentionally stays outside Root. A same-volume short
    # sibling avoids Windows long paths and cannot qualify Root data fallback.
    stage=root.parent/".decision-hub-publication-stage"
    stage.mkdir(exist_ok=True);_owned_parent(stage)
    preparer=ManagedFrozenPublicationPreparer(root,stage)
    archive=BundleArchive(root/"artifacts/research-publication-bundles",
        max_bundle_bytes=BUNDLE_BOUND,max_material_bytes=MATERIAL_BOUND)
    lifecycle=DurablePublicationLifecycle(database,archive,preparer=preparer)
    def observe_execution(value):
        logging.getLogger(__name__).warning(
            "publication_execution phase=%s claim_sha256=%s generation=%s state=%s reason_code=%s publication_stop_status=%s native_exited=%s",
            value.get("phase"),value.get("run_sha256"),value.get("generation"),
            value.get("state"),value.get("reason_code"),value.get("publication_stop_status"),value.get("native_exited"),
        )
    execution=PublicationExecutionCoordinator(observer=observe_execution)
    def produce(claim):
        if active_execution() is None:
            raise ValueError("publication_execution_scope_not_wired")
        checkpoint("produce")
        with lifecycle._ro() as session:
            lifecycle._owned(session,claim,"queued")
            return preparer.capture_and_prepare(session,run_id=claim.run_id,as_of=utcnow())
    worker=PublicationBundleWorker(lifecycle,produce)
    worker.execution=execution
    return ManagedPublicationBundleService(lifecycle,worker,execution)
