"""Actual helper bytes in the original consumer inventory/Windows lease."""

from __future__ import annotations

import hashlib
import os
import shutil
from types import SimpleNamespace

import pytest
from test_writer_boundary import CANDIDATE, MAIN

HELPER = "packages/kernel/decision_hub_kernel/application/perpetual_finalization.py"


@pytest.mark.skipif(os.name != "nt", reason="real immutable HANDLE test is Windows-specific")
def test_actual_helper_bytes_are_in_original_inventory_and_immutable_lease(tmp_path):
    from packages.kernel.decision_hub_kernel.persistence.callback_source_lease import (
        CallbackSourceLease,
    )
    from packages.kernel.decision_hub_kernel.persistence.original_preparation import (
        _ConsumerSourceGuard,
    )

    root = (tmp_path / "source-root").resolve()
    target = root / HELPER
    target.parent.mkdir(parents=True)
    shutil.copyfile(CANDIDATE / HELPER, target)
    before = target.read_bytes()
    graph = SimpleNamespace(files=(), matches=lambda: True, matches_identity=lambda: True)
    source = _ConsumerSourceGuard.capture(graph, root)
    assert dict(source.files)[HELPER] == hashlib.sha256(before).hexdigest()
    lease = CallbackSourceLease()
    try:
        held = lease.pin(source)
        assert HELPER in lease._expected
        assert held.matches()
        with pytest.raises(PermissionError):
            with target.open("ab") as output:
                output.write(b"\n# forbidden while immutable lease is held\n")
        assert target.read_bytes() == before
        assert held.matches()
    finally:
        lease.close()
    target.write_bytes(before + b"\n# changed only after closed lease\n")
    assert not source.matches()


def test_original_runtime_import_parser_reaches_new_helper():
    from packages.kernel.decision_hub_kernel.application import research_graph_recipe as recipe

    seen = set()
    pending = list(recipe._GRAPH_RECIPE_ROOTS)

    def locate(name):
        if not name.startswith("packages."):
            return None
        pieces = name.split(".")
        while len(pieces) >= 2:
            for ending in (".py", "/__init__.py"):
                relative = "/".join(pieces) + ending
                for root in (CANDIDATE, MAIN):
                    path = root / relative
                    if path.is_file():
                        return relative, path
            pieces.pop()
        return None

    while pending:
        located = locate(pending.pop())
        if located is None:
            continue
        relative, path = located
        if relative in seen:
            continue
        seen.add(relative)
        pending.extend(recipe._parse_import_names(relative, path.read_bytes()))
    assert HELPER in seen
    assert "packages/orchestration/langgraph/graphs/agentic_research_graph.py" in seen
