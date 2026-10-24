"""登记文件固定适配器实现与独立来源目录，执行时禁止替换。"""

import hashlib
import os
import sqlite3
import sys
from pathlib import Path

import httpx
import pydantic
from pydantic import ValidationError

from packages.core_v3.evaluation.replay_models import (
    OriginalRef,
    OriginCatalog,
    Record,
    SuiteRegistration,
)
from packages.core_v3.evaluation.replay_store import (
    file_ref,
    problem,
    read_json,
    read_original,
    resolve,
)


def implementation_digest() -> str:
    root = Path(__file__).resolve().parents[3]
    paths = sorted((root / "packages/core_v3").rglob("*.py"))
    paths.extend((root / "pyproject.toml", root / "uv.lock"))
    content = b"".join(
        path.relative_to(root).as_posix().encode()
        + b"\x00"
        + hashlib.sha256(path.read_bytes()).digest()
        for path in paths
    )
    content += repr(
        (sys.version, pydantic.__version__, httpx.__version__, sqlite3.sqlite_version)
    ).encode()
    return hashlib.sha256(content).hexdigest()


def write_bytes(path: Path, body: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())


def load_model[T: Record](root: Path, ref: OriginalRef, model: type[T]) -> T:
    read_json(root, ref)
    try:
        return model.model_validate_json(read_original(root, ref))
    except ValidationError:
        problem("registered_model_invalid", "corrupt")


def write_registration(root: Path, relative: str, registration: SuiteRegistration) -> OriginalRef:
    if registration.implementation_sha256 != implementation_digest():
        problem("implementation_not_current")
    for ref in (*registration.cases, registration.origin_catalog):
        read_original(root, ref)
    path = resolve(root, relative)
    write_bytes(path, registration.model_dump_json(indent=2).encode())
    return file_ref(root, path)


def checked_registration(
    root: Path, ref: OriginalRef, trusted_catalog_sha256: str
) -> tuple[SuiteRegistration, OriginCatalog]:
    registration = load_model(root, ref, SuiteRegistration)
    if registration.implementation_sha256 != implementation_digest():
        problem("registered_implementation_changed")
    if registration.origin_catalog.sha256 != trusted_catalog_sha256:
        problem("untrusted_origin_catalog")
    catalog = load_model(root, registration.origin_catalog, OriginCatalog)
    read_original(root, catalog.source_capture)
    return registration, catalog
