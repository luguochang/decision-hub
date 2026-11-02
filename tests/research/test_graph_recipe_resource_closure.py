"""Real manifest/capture/import boundary; no publication, database or auth bypass."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import hashlib
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from packages.kernel.decision_hub_kernel.application import (
    development_history_snapshot as snapshots,
)
from packages.kernel.decision_hub_kernel.application import research_graph_recipe as recipe
from packages.kernel.decision_hub_kernel.application import research_graph_recipe_v3 as v3
from packages.kernel.decision_hub_kernel.application import research_recipe_archive as archive
from packages.kernel.decision_hub_kernel.application.research_graph_history_versions import (
    original_publication_namespace,
)

RESOURCE = "packs/positioning/thresholds.v1.yaml"
FULL_RESOURCE = "packs/positioning/full-thresholds.yaml"
FEATURES = "packages.kernel.decision_hub_kernel.application.positioning_features"


@dataclass(frozen=True)
class ResourcePaths:
    root: Path
    data_dir: Path


ResourceCase = tuple[Path, ResourcePaths]


@pytest.fixture(scope="module")
def resource_case(tmp_path_factory: pytest.TempPathFactory) -> Generator[ResourceCase]:
    original_root = recipe._ROOT
    manifest = recipe._build_graph_recipe_manifest_v2()
    third = v3.graph_recipe_manifest_v3()
    repository = tmp_path_factory.mktemp("resource-repository") / "source"
    repository.mkdir()
    for item in (*manifest.source_files, *manifest.schema_files,
                 *third.source_files, *third.schema_files):
        raw = (original_root / item.path).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == item.payload_hash
        target = repository / item.path
        snapshots.native_history_path(target.parent).mkdir(parents=True, exist_ok=True)
        snapshots.native_history_path(target).write_bytes(raw)
    target = repository / third.registration.path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes((original_root / third.registration.path).read_bytes())
    resource = repository / RESOURCE
    resource.parent.mkdir(parents=True, exist_ok=True)
    resource.write_bytes((original_root / RESOURCE).read_bytes())
    development = repository / "data/development/resource-test"
    paths = ResourcePaths(root=development, data_dir=development / "data")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(recipe, "_ROOT", repository)
        patch.setattr(v3, "_ROOT", repository)
        patch.setattr(snapshots, "graph_recipe_manifest_v2", recipe._build_graph_recipe_manifest_v2)
        yield repository, paths


def capture(resource_case: ResourceCase) -> snapshots.DevelopmentHistorySnapshot:
    repository, paths = resource_case
    return snapshots.capture_current_development_snapshot(repository, paths)


def reopen(
    snapshot: snapshots.DevelopmentHistorySnapshot,
) -> tuple[snapshots.DevelopmentHistorySnapshot, dict[str, bytes]]:
    return snapshots.read_development_history_snapshot(
        snapshot, snapshot.manifest_json, snapshot.dependency_hash,
    )


def test_manifest_hashes_only_exact_declared_pack_input(resource_case: ResourceCase) -> None:
    manifest = recipe._build_graph_recipe_manifest_v2()
    sources = {item.path: item.payload_hash for item in manifest.source_files}
    assert RESOURCE in sources
    raw = (resource_case[0] / RESOURCE).read_bytes()
    assert sources[RESOURCE] == hashlib.sha256(raw).hexdigest()
    assert {name for name in sources if name.startswith("packs/")} == {RESOURCE, FULL_RESOURCE}


def test_captured_import_uses_real_snapshot_path_without_current_resource_fallback(
    resource_case: ResourceCase,
) -> None:
    snapshot = capture(resource_case)
    _, payloads = reopen(snapshot)
    live = resource_case[0] / RESOURCE
    original = live.read_bytes()
    live.unlink()
    try:
        with original_publication_namespace(
            "resource_" + uuid4().hex, payloads, snapshots.native_history_path(snapshot.root),
        ) as load:
            module = load(FEATURES)
            filename = module.__file__
            assert filename is not None
            assert Path(filename).resolve().is_relative_to(
                snapshots.native_history_path(snapshot.root).resolve(),
            )
            assert module._PATH.read_bytes() == original
            config: dict[str, Any] = module._CFG
            assert config["window_days"] == 90
            assert module._PATH == Path(filename).resolve().parents[4] / RESOURCE
    finally:
        live.write_bytes(original)


@pytest.mark.parametrize("damage", ["missing", "tampered"])
def test_missing_or_tampered_snapshot_resource_fails_strict_reopen(
    resource_case: ResourceCase, damage: str,
) -> None:
    snapshot = capture(resource_case)
    target = snapshots.native_history_path(snapshot.root / RESOURCE)
    assert target.exists(), "the legitimate capture must include the input"
    raw = target.read_bytes()
    try:
        if damage == "missing":
            target.unlink()
        else:
            target.write_bytes(raw + b"\n# changed\n")
        with pytest.raises(ValueError, match="development_history_snapshot_(invalid|unavailable)"):
            reopen(snapshot)
    finally:
        target.write_bytes(raw)
    assert reopen(snapshot)[0] == snapshot


def test_resource_change_invalidates_memo_and_creates_new_snapshot_identity(
    resource_case: ResourceCase,
) -> None:
    first = recipe._build_graph_recipe_manifest_v2()
    assert RESOURCE in {item.path for item in first.source_files}
    assert recipe._manifest_fingerprint(first) is not None
    prior = capture(resource_case)
    target = resource_case[0] / RESOURCE
    raw = target.read_bytes()
    try:
        target.write_bytes(raw + b"\n# new declared input\n")
        assert recipe._manifest_fingerprint(first) is None
        changed = capture(resource_case)
        assert changed.dependency_hash != prior.dependency_hash
        assert reopen(prior)[0] == prior
        assert reopen(changed)[1][RESOURCE] != reopen(prior)[1][RESOURCE]
    finally:
        target.write_bytes(raw)


def test_absent_required_current_resource_is_not_silently_omitted(
    resource_case: ResourceCase,
) -> None:
    path = resource_case[0] / RESOURCE
    original = path.read_bytes()
    path.unlink()
    try:
        with pytest.raises(FileNotFoundError):
            recipe._build_graph_recipe_manifest_v2()
    finally:
        path.write_bytes(original)


def test_feature_absent_does_not_add_unrelated_pack_input(resource_case: ResourceCase) -> None:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(recipe, "_GRAPH_RECIPE_ROOTS", (
            "packages.kernel.decision_hub_kernel.ports.positioning",
        ))
        manifest = recipe._build_graph_recipe_manifest_v2()
    assert not any(item.path.startswith("packs/") for item in manifest.source_files)


def test_undeclared_non_python_payload_is_not_treated_as_a_resource() -> None:
    with pytest.raises(SyntaxError):
        recipe._parse_import_names("packs/unregistered/input.yaml", b"invalid: yaml !")


def test_read_only_archive_plan_matches_declared_resource_manifest(
    resource_case: ResourceCase,
) -> None:
    manifest = recipe._build_graph_recipe_manifest_v2()
    planned = archive._planned_manifest(resource_case[0], {}, manifest.runtime_versions)
    assert planned == manifest.model_dump(mode="json")


def test_v3_declares_the_same_required_pack_input(resource_case: ResourceCase) -> None:
    manifest = v3.graph_recipe_manifest_v3()
    sources = {item.path: item.payload_hash for item in manifest.source_files}
    raw = (resource_case[0] / RESOURCE).read_bytes()
    assert sources[RESOURCE] == hashlib.sha256(raw).hexdigest()
    assert {name for name in sources if name.startswith("packs/")} == {RESOURCE, FULL_RESOURCE}


def test_v3_archive_plan_matches_declared_resource_manifest(resource_case: ResourceCase) -> None:
    manifest = v3.graph_recipe_manifest_v3()
    planned = archive._planned_manifest(resource_case[0], {}, manifest.runtime_versions, version=3)
    assert planned == manifest.model_dump(mode="json")


def test_archive_rejects_unknown_resource_declaration(resource_case: ResourceCase) -> None:
    relative = "packages/kernel/decision_hub_kernel/application/research_graph_resources.py"
    raw = (resource_case[0] / relative).read_bytes().replace(
        b"packs/positioning/thresholds.v1.yaml", b"packs/positioning/unknown.yaml",
    )
    runtime = recipe._manifest_runtime_versions()
    with pytest.raises(ValueError, match="research_graph_resource_declaration_invalid"):
        archive._planned_manifest(resource_case[0], {relative: raw}, runtime)
