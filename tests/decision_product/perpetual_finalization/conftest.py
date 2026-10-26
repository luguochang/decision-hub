"""Use one complete checkout and record actual first-party module provenance."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parent
PINS = json.loads((PACKAGE_ROOT / "source-pins.json").read_text(encoding="utf-8"))
OBSERVED: dict[str, tuple[str, str]] = {}

if os.environ.get("FINALIZATION_BASELINE") == "1":
    raise pytest.UsageError(
        "This delivery package requires adopted sources; unset FINALIZATION_BASELINE."
    )


def _source_root() -> Path:
    configured = os.environ.get("DECISION_HUB_TEST_SOURCE_ROOT")
    if configured:
        root = Path(configured).resolve(strict=True)
    else:
        current = Path.cwd().resolve(strict=True)
        roots = (current, *current.parents)
        root = next(
            (path for path in roots if (path / "pyproject.toml").is_file()
             and (path / "packages").is_dir()),
            None,
        )
        if root is None:
            raise pytest.UsageError(
                "Run from a complete checkout, or set DECISION_HUB_TEST_SOURCE_ROOT."
            )
    missing = [relative for relative in PINS["required_files"] if not (root / relative).is_file()]
    if missing:
        raise pytest.UsageError(
            f"Incomplete source checkout {root}: {missing}. The D repair tree is incremental; "
            "set DECISION_HUB_TEST_SOURCE_ROOT to Main or another complete checkout."
        )
    for relative, expected in PINS["files"].items():
        path = (root / relative).resolve(strict=True)
        if not path.is_relative_to(root):
            raise pytest.UsageError(f"Pinned source escapes selected root: {path}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise pytest.UsageError(f"Source SHA differs from original Main22 scope: {path}")
    return root


SOURCE_ROOT = _source_root()
os.environ["DECISION_HUB_TEST_SOURCE_ROOT"] = str(SOURCE_ROOT)
sys.path.insert(0, str(SOURCE_ROOT))
sys.dont_write_bytecode = True


def _output_root() -> Path:
    configured = os.environ.get("DECISION_HUB_TEST_OUTPUT_ROOT")
    if not configured:
        raise pytest.UsageError("Set DECISION_HUB_TEST_OUTPUT_ROOT to a private output directory.")
    root = Path(configured).resolve()
    if root.is_relative_to(SOURCE_ROOT) or root.is_relative_to(PACKAGE_ROOT):
        raise pytest.UsageError(
            "DECISION_HUB_TEST_OUTPUT_ROOT must be outside source and test package."
        )
    root.mkdir(parents=True, exist_ok=True)
    runtime = root / "runtime-data"
    configured_data = os.environ.get("DECISION_HUB_DATA_DIR")
    if configured_data and Path(configured_data).resolve() != runtime:
        raise pytest.UsageError("DECISION_HUB_DATA_DIR must equal the output root/runtime-data.")
    os.environ["DECISION_HUB_DATA_DIR"] = str(runtime)
    runtime.mkdir(parents=True, exist_ok=True)
    return root


OUTPUT_ROOT = _output_root()


def _loaded_sources() -> tuple[list[dict[str, Any]], list[str]]:
    sources = []
    errors = []
    for name, module in sorted(tuple(sys.modules.items())):
        if name.partition(".")[0] not in {"packages", "apps"} or module is None:
            continue
        filename = getattr(module, "__file__", None)
        if filename is None:
            paths = getattr(module, "__path__", ())
            expected = SOURCE_ROOT.joinpath(*name.split("."))
            if not paths or any(Path(path).resolve() != expected for path in paths):
                errors.append(f"Foreign or missing namespace path: {name}")
            continue
        path = Path(filename).resolve(strict=True)
        relative = "/".join(name.split("."))
        expected = (SOURCE_ROOT / f"{relative}.py", SOURCE_ROOT / relative / "__init__.py")
        spec = getattr(module, "__spec__", None)
        origin = getattr(spec, "origin", None)
        if path not in expected or not origin or Path(origin).resolve() != path:
            errors.append(f"Foreign module origin: {name}: {path}; spec={origin}")
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        pinned = PINS["files"].get(path.relative_to(SOURCE_ROOT).as_posix())
        if pinned is not None and digest != pinned:
            errors.append(f"Pinned source SHA changed: {name}")
        identity = (str(path), digest)
        if OBSERVED.setdefault(name, identity) != identity:
            errors.append(f"Loaded source changed during test session: {name}")
        sources.append({"module": name, "file": str(path), "sha256": digest})
    return sources, errors


def pytest_collection_finish(session: pytest.Session) -> None:
    _, errors = _loaded_sources()
    if errors:
        raise pytest.UsageError("; ".join(errors))


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    sources, errors = _loaded_sources()
    if errors:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    destination = OUTPUT_ROOT / "perpetual-finalization" / "loaded-sources.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as output:
        json.dump(
            {
                "exitstatus": int(session.exitstatus),
                "pytest_exitstatus_before_provenance": int(exitstatus),
                "source_root": str(SOURCE_ROOT),
                "output_root": str(OUTPUT_ROOT),
                "data_dir": os.environ["DECISION_HUB_DATA_DIR"],
                "normal_imports_only": True,
                "sources": sources,
                "provenance_errors": errors,
                "scope": "packaged original C22; synthetic proof and private SQLite",
            },
            output,
            indent=2,
        )
