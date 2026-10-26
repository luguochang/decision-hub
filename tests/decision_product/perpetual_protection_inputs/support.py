"""Normal imports from a complete checkout; never reload or replace product modules."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parent
CHECKOUT_ROOT = PACKAGE_ROOT.parents[2]
SOURCE_ROOT = Path(os.environ.get("PERPETUAL_INPUT_SOURCE_ROOT", str(CHECKOUT_ROOT))).resolve()
MAIN = SOURCE_ROOT
ROOT = PACKAGE_ROOT
LOADED: dict[str, dict[str, str]] = {}


def load(relative: str) -> Any:
    target = SOURCE_ROOT / relative
    if not target.is_file():
        raise RuntimeError("complete delivery checkout required: " + relative)
    name = ".".join(Path(relative).with_suffix("").parts)
    module = importlib.import_module(name)
    if not isinstance(module.__file__, str) or Path(module.__file__).resolve() != target.resolve():
        raise RuntimeError("SourceRoot must match the complete checkout on Python's import path")
    LOADED[name] = dict(
        path=str(target.resolve()), sha256=hashlib.sha256(target.read_bytes()).hexdigest()
    )
    return module


def adapter() -> Any:
    load("packages/kernel/decision_hub_kernel/application/okx_perpetual_source.py")
    load("packages/provider_adapters/market/perpetual_trade.py")
    return load("packages/provider_adapters/market/okx_research.py")


def synthetic_fixture(name: str) -> dict[str, Any]:
    return json.loads((PACKAGE_ROOT / "fixtures" / name).read_bytes())
