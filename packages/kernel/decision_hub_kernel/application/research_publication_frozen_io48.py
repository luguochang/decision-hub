"""Explicit server runtime and frozen-consumption IO for the next host only.

No Path substitution, source loading from material, or root-data fallback.
An audit hook is inactive outside its owned consumption scope. Every accepted
file is exact, entry/exit checked, and unknown numeric descriptors are denied.
This uninstalled candidate is not an authority or a publication proof.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import sys
from urllib.parse import unquote, urlsplit


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def key(path):
    spelling = os.fspath(path)
    if spelling.startswith("\\\\?\\"):
        spelling = spelling[4:]
    return os.path.normcase(os.path.abspath(spelling))


@dataclass(frozen=True)
class InterpreterAlias:
    logical_root: Path
    resolved_root: Path
    executable_sha256: str
    exact_version: str

    def require_unchanged(self):
        alias, target = self.logical_root.absolute(), self.resolved_root.absolute()
        if (alias.parent != target.parent or alias == target
                or not alias.is_junction() or alias.is_symlink()
                or alias.resolve(strict=True) != target
                or key(sys._base_executable) != key(alias / "python.exe")
                or sys.version != self.exact_version):
            raise ValueError("frozen_runtime_exact_interpreter_alias_changed")
        self.require_real(alias.parent)
        self.require_real(target)
        if digest((target / "python.exe").read_bytes()) != self.executable_sha256:
            raise ValueError("frozen_runtime_exact_interpreter_executable_changed")

    def require_real(self, path, *, allow_absent=False):
        path = Path(path).absolute()
        current = Path(path.anchor)
        for part in path.parts[1:]:
            current /= part
            try:
                status = current.lstat()
            except FileNotFoundError:
                if allow_absent:
                    return
                raise
            if current.is_symlink() or getattr(status, "st_file_attributes", 0) & 0x400:
                raise ValueError("frozen_runtime_unexpected_link")

    def require_path(self, path, *, allow_absent=False):
        path = Path(path).absolute()
        try:
            relative = path.relative_to(self.logical_root.absolute())
        except ValueError:
            self.require_real(path,allow_absent=allow_absent)
            return path
        self.require_unchanged()
        actual = self.resolved_root.joinpath(relative)
        self.require_real(actual,allow_absent=allow_absent)
        return actual


_CURRENT_IO = ContextVar("publication_frozen_consumption_io48", default=None)
_HOOK_INSTALLED = False

def _dispatch_audit(event,args):
    current=_CURRENT_IO.get()
    if current is not None:
        current._audit(event,args)


class FrozenConsumptionIO:
    def __init__(self, *, root, sources, authorization, staged, runtime,
                 native_database, interpreter):
        self.root = Path(root).absolute()
        self.native_database = key(native_database)
        self.interpreter = interpreter
        self.sources = self._exact(sources)
        self.authorization_files = self._exact(authorization)
        self.staged = self._exact(staged)
        self.runtime = self._exact(runtime)
        if any(p == key(self.root) or p.startswith(key(self.root) + os.sep) for p in self.staged):
            raise ValueError("frozen_io_stage_must_be_owned_outside_root")
        self.active = False
        self.used = False
        self._authorization = ContextVar("frozen_publication_authorization_io47", default=frozenset())
        self.opens = []
        self.denied = []
        for path in self.sources:
            if not path.endswith(".py"):
                raise ValueError("frozen_io_normal_sources_must_be_python")
        if set(self.sources) & set(self.authorization_files):
            raise ValueError("frozen_io_source_authorization_roles_overlap")
        self._all = {**self.sources, **self.authorization_files, **self.staged, **self.runtime}
        if len(self._all) != sum(map(len, (self.sources, self.authorization_files, self.staged, self.runtime))):
            raise ValueError("frozen_io_resource_roles_overlap")

    @staticmethod
    def _exact(values):
        result = {}
        for path, expected in values.items():
            normalized = key(path)
            if normalized in result or set(expected) != {"sha256", "bytes", "present"}:
                raise ValueError("frozen_io_exact_resource_descriptor_required")
            result[normalized] = dict(expected)
        return result

    def require_unchanged(self):
        self.interpreter.require_unchanged()
        with self.authorization(self.authorization_files):
            for path, expected in self._all.items():
                actual = self.interpreter.require_path(Path(path),allow_absent=(
                    path in self.runtime and expected["present"] is False))
                if actual.exists() is not expected["present"]:
                    raise ValueError("frozen_io_declared_presence_changed")
                if expected["present"]:
                    status = actual.lstat()
                    if actual.is_symlink() or getattr(status, "st_file_attributes", 0) & 0x400:
                        raise ValueError("frozen_io_final_file_link_forbidden")
                    if status.st_size != expected["bytes"]:
                        raise ValueError("frozen_io_declared_size_changed")
                    raw = actual.read_bytes()
                    if digest(raw) != expected["sha256"]:
                        raise ValueError("frozen_io_declared_whole_hash_changed")

    @contextmanager
    def authorization(self, exact_paths):
        allowed = frozenset(key(p) for p in exact_paths)
        if not allowed <= self.authorization_files.keys():
            raise ValueError("frozen_io_undeclared_authorization_resource")
        token = self._authorization.set(allowed)
        try:
            yield
        finally:
            self._authorization.reset(token)

    def read_authorization(self, path, original_reader):
        normalized = key(path)
        if normalized in self.sources:
            return original_reader()
        with self.authorization((normalized,)):
            raw = original_reader()
        expected = self.authorization_files[normalized]
        if len(raw) != expected["bytes"] or digest(raw) != expected["sha256"]:
            raise ValueError("frozen_io_authorization_whole_bytes_changed")
        return raw

    def _audit(self, event, args):
        if not self.active:
            return
        if event == "sqlite3.connect":
            raw = args[0]
            if type(raw) is not str:
                self._reject("unknown_sqlite_descriptor")
            if raw.startswith("file:"):
                parsed = urlsplit(raw)
                path = unquote(parsed.path)
                if os.name == "nt" and path.startswith("/"):
                    path = path[1:]
                if parsed.query != "mode=ro":
                    self._reject("native_database_must_be_readonly")
            else:
                self._reject("native_database_uri_required")
            if key(path) != self.native_database:
                self._reject("unknown_native_database")
        if event != "open":
            return
        path, mode, flags = args
        if isinstance(path, int):
            self._reject("unknown_numeric_descriptor")
        if not isinstance(path, (str, bytes, os.PathLike)):
            self._reject("unknown_file_descriptor")
        if (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
                isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)):
            self._reject("consumption_write_forbidden")
        normalized = key(os.fsdecode(path))
        allowed = (normalized in self.sources or normalized in self.staged
                   or normalized in self.runtime or normalized in self._authorization.get())
        if not allowed:
            category = "root_data_fallback" if normalized.startswith(key(self.root) + os.sep) else "undeclared_file"
            self._reject(category, normalized)
        self.opens.append({"path": normalized, "role": "authorization" if normalized in self._authorization.get()
            else "normal_source" if normalized in self.sources else "frozen_stage" if normalized in self.staged
            else "runtime"})

    def _reject(self, category, path=None):
        self.denied.append({"category": category, "path": path})
        raise ValueError("frozen_io_" + category)

    def __enter__(self):
        if self.active or self.used:
            raise ValueError("frozen_io_single_consumption_scope_required")
        self.require_unchanged()
        global _HOOK_INSTALLED
        if _CURRENT_IO.get() is not None:
            raise ValueError("frozen_io_nested_consumption_scope_forbidden")
        if not _HOOK_INSTALLED:
            sys.addaudithook(_dispatch_audit)
            _HOOK_INSTALLED = True
        self._scope_token = _CURRENT_IO.set(self)
        self.used = True
        self.active = True
        return self

    def __exit__(self, kind, value, trace):
        self.active = False
        _CURRENT_IO.reset(self._scope_token)
        if kind is None:
            self.require_unchanged()
        return False
