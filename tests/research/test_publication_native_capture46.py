"""Private capture-tool boundaries; no Root DB, consumer, or HTTP run."""
import importlib.util
import json
import os
from pathlib import Path
import sys

import pytest

from packages.kernel.decision_hub_kernel.application.research_publication_resources import FrozenResource


@pytest.fixture
def capture():
    path = Path(__file__).parents[2] / "tools/ops/capture_publication_native_material46.py"
    specification = importlib.util.spec_from_file_location("_capture_private_control46", path)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def census(capture, tmp_path):
    class Closure:
        entries = (FrozenResource("selected-installation", "receipt.json", "archive/receipt.json",
            "a" * 64, 1, "data_resource"),)
    return capture.FileCensus(tmp_path, Closure())


def test_actual_path_membership_never_enlarges_declared_closure(capture, tmp_path):
    value = census(capture, tmp_path)
    value.active = True
    original = str(tmp_path / "archive/receipt.json")
    value.audit("open", (original, "r", os.O_RDONLY))
    value.audit("open", (original, "r", os.O_RDONLY))
    value.audit("open", (str(tmp_path / "absolute-original-report.json"), "r", os.O_RDONLY))
    result = value.result()
    assert result["actual_open_count"] == 3
    assert result["unknown_count"] == 1
    assert result["declared_data_coverage"] == "UNKNOWN"
    assert next(item for item in result["entries"] if item["kind"] == "data_resource")["open_count"] == 2
    assert next(item for item in result["entries"] if item["kind"] == "data_resource")["original_path"] == original


def test_scope_excludes_own_artifact_io_and_rejects_consumer_write(capture, tmp_path):
    value = census(capture, tmp_path)
    value.audit("open", (str(tmp_path / "owned-output.json"), "w", os.O_WRONLY | os.O_CREAT))
    assert value.count == 0
    value.active = True
    with pytest.raises(ValueError, match="consumer_file_write_forbidden"):
        value.audit("open", (str(tmp_path / "unexpected.json"), "w", os.O_WRONLY))


def test_descriptor_cannot_be_claimed_as_declared_data(capture, tmp_path):
    value = census(capture, tmp_path)
    value.active = True
    value.audit("open", (41, "r", os.O_RDONLY))
    assert value.result()["unknown_count"] == 1
    assert value.result()["entries"][0]["kind"] == "unresolved_descriptor_dependency"


def test_file_census_has_hard_bound_before_following_unknown_dependencies(capture, tmp_path):
    value = census(capture, tmp_path)
    value.active = True
    value.count = capture.MAX_FILE_EVENTS
    with pytest.raises(ValueError, match="file_census_event_bound"):
        value.audit("open", (str(tmp_path / "x.json"), "r", os.O_RDONLY))


def test_streamed_exact_native_json_preserves_cells_and_reads_back(capture, tmp_path):
    target = tmp_path / "private.json"
    data = {"cells": [{"kind": "integer", "value": "9223372036854775807"},
        {"kind": "real", "value": "-0x0.0p+0"}, {"kind": "text", "value": "原字节"}]}
    receipt = capture.save(target, data, bound=1024)
    assert json.loads(target.read_bytes()) == data
    assert (receipt["sha256"], receipt["bytes"]) == capture.file_sha(target)
    with pytest.raises(ValueError, match="private_file_bound"):
        capture.save(tmp_path / "preserved-partial.json", {"x": "y" * 100}, bound=10)
    assert (tmp_path / "preserved-partial.json").exists()


def test_wrong_pinned_helper_is_never_executed_or_added_to_package_search(capture, tmp_path):
    helper = tmp_path / "helper.py"
    helper.write_text("raise RuntimeError('must not execute')\n")
    original = tuple(sys.path)
    with pytest.raises(ValueError, match="helper_pin_or_namespace_changed"):
        capture.load_pinned(helper, "0" * 64, "_never_execute_unpinned46")
    assert tuple(sys.path) == original
    assert "_never_execute_unpinned46" not in sys.modules
