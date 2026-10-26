"""Use one complete checkout and record actual first-party module provenance."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parent
REQUIRED_FILES = (
    "pyproject.toml",
    "packages/kernel/decision_hub_kernel/persistence/db.py",
    "packages/runtime_adapters/dsh_runtime/client.py",
    "packages/provider_adapters/research/fact_pack.py",
    "packages/orchestration/langgraph/graphs/agentic_research_graph.py",
)
OBSERVED: dict[str, tuple[str, str]] = {}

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
    missing = [relative for relative in REQUIRED_FILES if not (root / relative).is_file()]
    if missing:
        raise pytest.UsageError(
            f"Incomplete source checkout {root}: {missing}. The D repair tree is incremental; "
            "set DECISION_HUB_TEST_SOURCE_ROOT to Main or another complete checkout."
        )
    return root


SOURCE_ROOT = _source_root()
os.environ["DECISION_HUB_TEST_SOURCE_ROOT"] = str(SOURCE_ROOT)
sys.path.insert(0, str(SOURCE_ROOT))
sys.dont_write_bytecode = True


def _output_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    configured = os.environ.get("DECISION_HUB_TEST_OUTPUT_ROOT")
    root = (
        Path(configured).resolve()
        if configured
        else tmp_path_factory.mktemp("perpetual-blocked-slice")
    )
    if root.is_relative_to(SOURCE_ROOT) or root.is_relative_to(PACKAGE_ROOT):
        raise pytest.UsageError(
            "DECISION_HUB_TEST_OUTPUT_ROOT must be outside source and test package."
        )
    root.mkdir(parents=True, exist_ok=True)
    return root


OUTPUT_ROOT: Path | None = None


@pytest.fixture(scope="session", autouse=True)
def _private_output(tmp_path_factory: pytest.TempPathFactory) -> Path:
    global OUTPUT_ROOT
    OUTPUT_ROOT = _output_root(tmp_path_factory)
    return OUTPUT_ROOT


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
    if OUTPUT_ROOT is None:
        return
    destination = OUTPUT_ROOT / "perpetual-blocked-slice" / "loaded-sources.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as output:
        json.dump(
            {
                "exitstatus": int(session.exitstatus),
                "pytest_exitstatus_before_provenance": int(exitstatus),
                "source_root": str(SOURCE_ROOT),
                "output_root": str(OUTPUT_ROOT),
                "data_dir": os.environ.get("DECISION_HUB_DATA_DIR"),
                "normal_imports_only": True,
                "sources": sources,
                "provenance_errors": errors,
                "scope": (
                    "original five bounded post-admission assertions; "
                    "no complete auth/business replay"
                ),
            },
            output,
            indent=2,
        )


@pytest.fixture
def graph_module() -> ModuleType:
    """Return a normal module from the selected complete checkout; never overlay it."""
    module = importlib.import_module(
        "packages.orchestration.langgraph.graphs.agentic_research_graph"
    )
    expected = SOURCE_ROOT / "packages/orchestration/langgraph/graphs/agentic_research_graph.py"
    filename = module.__file__
    origin = getattr(module.__spec__, "origin", None)
    if filename is None or Path(filename).resolve() != expected.resolve() or not origin:
        raise pytest.UsageError("Graph import must come from the complete selected SourceRoot")
    if Path(origin).resolve() != expected.resolve():
        raise pytest.UsageError("Graph spec origin differs from its real source file")
    return module
