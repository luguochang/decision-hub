"""Select a complete source checkout and keep test artifacts outside it."""

# pyright: strict

from __future__ import annotations

import hashlib
import importlib
import json
import os
import sys
import tempfile
from pathlib import Path
from types import ModuleType
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
_REQUIRED = (
    "pyproject.toml",
    "packages/kernel/decision_hub_kernel/persistence/db.py",
    "packages/kernel/decision_hub_kernel/application/historical_review_material.py",
    "packages/kernel/decision_hub_kernel/application/perpetual_review_materials.py",
    "packages/runtime_adapters/dsh_runtime/client.py",
    "packages/provider_adapters/historical/research.py",
)


def source_root() -> Path:
    configured = os.environ.get("DECISION_HUB_TEST_SOURCE_ROOT")
    if configured:
        root = Path(configured).resolve(strict=True)
    else:
        root = next(
            (
                path
                for path in (Path.cwd(), *Path.cwd().parents)
                if (path / "pyproject.toml").is_file() and (path / "packages").is_dir()
            ),
            PACKAGE_ROOT.parents[2],
        ).resolve()
    missing = [relative for relative in _REQUIRED if not (root / relative).is_file()]
    if missing:
        raise RuntimeError(
            "A complete source checkout is required; set DECISION_HUB_TEST_SOURCE_ROOT. "
            f"Selected {root}; missing {missing}. Drepair is an incomplete repair tree."
        )
    source = str(root)
    if source in sys.path:
        sys.path.remove(source)
    sys.path.insert(0, source)
    return root


SOURCE_ROOT = source_root()


def output_root() -> Path:
    base = Path(
        os.environ.get(
            "DECISION_HUB_TEST_OUTPUT_ROOT",
            str(Path(tempfile.gettempdir()) / "decision-hub-packaged-tests"),
        )
    ).resolve()
    if base == SOURCE_ROOT or SOURCE_ROOT in base.parents:
        raise RuntimeError("Test artifacts must be outside the complete source checkout")
    result = base / "historical_review_material"
    (result / "native").mkdir(parents=True, exist_ok=True)
    return result


OUTPUT_ROOT = output_root()


def normal_import(name: str, relative: str) -> Any:
    """Use normal imports, then reject any cached module from another checkout."""
    module: ModuleType = importlib.import_module(name)
    origin = module.__file__
    if origin is None or Path(origin).resolve(strict=True) != (SOURCE_ROOT / relative).resolve(
        strict=True
    ):
        raise RuntimeError(f"Foreign production module {name}: {origin}")
    return module


def write_imports(records: list[dict[str, str]]) -> None:
    loaded: list[dict[str, str | bool]] = []
    for name, module in sorted(tuple(sys.modules.items())):
        if name not in {"packages", "apps"} and not name.startswith(("packages.", "apps.")):
            continue
        origin = getattr(module, "__file__", None)
        if not isinstance(origin, str):
            continue
        path = Path(origin).resolve(strict=True)
        spec_origin = getattr(getattr(module, "__spec__", None), "origin", None)
        loaded.append(
            {
                "module": name,
                "file": str(path),
                "spec_origin": str(spec_origin),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "within_selected_source": path.is_relative_to(SOURCE_ROOT),
            }
        )
    (OUTPUT_ROOT / "imports-source.json").write_text(
        json.dumps(
            {
                "source_root": str(SOURCE_ROOT),
                "modules": records,
                "loaded_production_modules": loaded,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
