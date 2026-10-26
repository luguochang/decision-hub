"""Only this package checks source imports and emits an optional create-only receipt."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from .support import LOADED, SOURCE_ROOT, adapter, load


@pytest.fixture(scope="package", autouse=True)
def checked_source_imports() -> Iterator[None]:
    LOADED.clear()
    load("packages/kernel/decision_hub_kernel/ports/perpetual_protection_reference.py")
    adapter()
    yield
    target = os.environ.get("PERPETUAL_INPUT_IMPORT_PROOF")
    if target:
        with Path(target).open("x", encoding="utf-8") as stream:
            json.dump(
                dict(
                    source_root=str(SOURCE_ROOT),
                    imports=LOADED,
                    scope="this test package; the caller owns the overall pytest terminal",
                ),
                stream,
                indent=2,
            )
