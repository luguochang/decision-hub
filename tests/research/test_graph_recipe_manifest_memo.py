"""Pure construction memo tests; no DB, business permission or wall-time claim."""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from types import CodeType, FrameType, FunctionType
from typing import cast

import pytest

from packages.kernel.decision_hub_kernel.application import research_graph_recipe as recipe

ROOTS = (
    "packages.kernel.decision_hub_kernel.application.research_graph_binding",
    "packages.kernel.decision_hub_kernel.application.research_graph_recipe",
    "packages.kernel.decision_hub_kernel.application.research_graph_projection_v2",
    "packages.kernel.decision_hub_kernel.decision.citation_membership_v2",
    "packages.kernel.decision_hub_kernel.decision.action_comparison",
    "packages.kernel.decision_hub_kernel.decision.perpetual_publication",
)


def implementation(name: str) -> FunctionType:
    return cast(FunctionType, getattr(recipe, name))


build_manifest = cast(
    Callable[[], recipe.GraphRecipeManifestV2],
    implementation("_build_graph_recipe_manifest_v2"),
)
package_inventory = cast(
    Callable[[Path], tuple[str, ...] | None],
    implementation("_package_python_inventory"),
)
resolve_module = cast(Callable[[str], Path | None], implementation("_module_file"))


def implementation_code(name: str) -> CodeType:
    return implementation(name).__code__


def write_module(root: Path, name: str, text: str) -> Path:
    path = root.joinpath(*name.split(".")).with_suffix(".py")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for index, name in enumerate(ROOTS):
        write_module(tmp_path, name, f"VALUE = {index}\n")
    schema = tmp_path / "contracts/schemas/example.json"
    schema.parent.mkdir(parents=True)
    schema.write_text('{"type":"object"}', encoding="utf-8", newline="\n")
    monkeypatch.setattr(recipe, "_ROOT", tmp_path)
    monkeypatch.setattr(recipe, "_manifest_memo", None)
    monkeypatch.setattr(recipe, "_import_names_memo", {})
    monkeypatch.setattr(recipe, "_import_names_bytes", 0)
    return tmp_path


@contextmanager
def builder_calls() -> Generator[list[int]]:
    calls: list[int] = []
    code = implementation_code("_build_graph_recipe_manifest_v2")
    previous = sys.getprofile()

    def observe(frame: FrameType, event: str, _arg: object) -> None:
        if event == "call" and frame.f_code is code:
            calls.append(1)

    sys.setprofile(observe)
    try:
        yield calls
    finally:
        sys.setprofile(previous)


def canonical(value: recipe.GraphRecipeManifestV2) -> str:
    return recipe.observation_json(value.model_dump(mode="json"))


def test_more_than_4096_unrelated_directories_do_not_force_repeated_builds(tree: Path) -> None:
    for number in range(4100):
        (tree / "packages" / f"unrelated_{number}").mkdir()
    expected = canonical(build_manifest())
    assert package_inventory(tree) is None  # Original budget is unchanged.
    with builder_calls() as calls:
        first = recipe.graph_recipe_manifest_v2()
        second = recipe.graph_recipe_manifest_v2()
    assert canonical(first) == canonical(second) == expected
    assert len(calls) == 1


@pytest.mark.parametrize("name", ROOTS)
def test_every_initial_root_is_rechecked_when_previously_absent(tree: Path, name: str) -> None:
    path = tree.joinpath(*name.split(".")).with_suffix(".py")
    path.unlink()
    before = recipe.graph_recipe_manifest_v2()
    path.write_text("ADDED = True\n", encoding="utf-8", newline="\n")
    with builder_calls() as calls:
        after = recipe.graph_recipe_manifest_v2()
    assert len(calls) == 1
    assert path.relative_to(tree).as_posix() not in {row.path for row in before.source_files}
    assert path.relative_to(tree).as_posix() in {row.path for row in after.source_files}
    assert canonical(after) == canonical(build_manifest())


@pytest.mark.parametrize("mode", ["absent", "parent_fallback", "file_priority"])
def test_import_resolution_changes_invalidate_the_memo(tree: Path, mode: str) -> None:
    write_module(tree, ROOTS[0], "from packages.optional import child\n")
    if mode != "absent":
        write_module(tree, "packages.optional.__init__", "BASE = True\n")
    recipe.graph_recipe_manifest_v2()
    name = "packages.optional" if mode == "file_priority" else "packages.optional.child"
    path = write_module(tree, name, "NEW = True\n")
    with builder_calls() as calls:
        value = recipe.graph_recipe_manifest_v2()
    assert len(calls) == 1
    assert path.relative_to(tree).as_posix() in {row.path for row in value.source_files}
    assert canonical(value) == canonical(build_manifest())


def test_alias_retarget_to_equal_bytes_invalidates_resolution_identity(tree: Path) -> None:
    import _winapi

    targets = [tree / "target_one", tree / "target_two"]
    for target in targets:
        target.mkdir()
        (target / "__init__.py").write_text("SAME = True\n", encoding="utf-8", newline="\n")
    link = tree / "packages/alias"
    _winapi.CreateJunction(str(targets[0]), str(link))
    write_module(tree, ROOTS[0], "import packages.alias\n")
    try:
        before = recipe.graph_recipe_manifest_v2()
        os.rmdir(link)
        _winapi.CreateJunction(str(targets[1]), str(link))
        with builder_calls() as calls:
            after = recipe.graph_recipe_manifest_v2()
        assert len(calls) == 1
        assert canonical(after) == canonical(before)
    finally:
        os.rmdir(link)


def test_same_name_same_mtime_source_rewrite_rebuilds_from_actual_bytes(tree: Path) -> None:
    before = recipe.graph_recipe_manifest_v2()
    path = tree.joinpath(*ROOTS[0].split(".")).with_suffix(".py")
    old = path.stat()
    path.write_text("VALUE = 9\n", encoding="utf-8", newline="\n")
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    with builder_calls() as calls:
        after = recipe.graph_recipe_manifest_v2()
    expected = hashlib.sha256(b"VALUE = 9\n").hexdigest()
    assert len(calls) == 1
    assert canonical(after) != canonical(before)
    assert (
        next(
            row.payload_hash
            for row in after.source_files
            if row.path == path.relative_to(tree).as_posix()
        )
        == expected
    )


@pytest.mark.parametrize("change", ["schema_bytes", "schema_names", "runtime"])
def test_schema_and_runtime_changes_rebuild(
    tree: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    before = recipe.graph_recipe_manifest_v2()
    if change == "runtime":
        monkeypatch.setattr(recipe.sqlite3, "sqlite_version", "synthetic-runtime-drift")
    else:
        name = "example.json" if change == "schema_bytes" else "added.yaml"
        (tree / "contracts/schemas" / name).write_text("{}", encoding="utf-8", newline="\n")
    with builder_calls() as calls:
        after = recipe.graph_recipe_manifest_v2()
    assert len(calls) == 1
    assert canonical(before) != canonical(after)
    assert canonical(after) == canonical(build_manifest())


def test_changed_loaded_helper_keeps_original_builder_fallback(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = canonical(recipe.graph_recipe_manifest_v2())
    original = resolve_module

    def changed(name: str) -> Path | None:
        return original(name)

    monkeypatch.setattr(recipe, "_module_file", changed)
    with builder_calls() as calls:
        assert canonical(recipe.graph_recipe_manifest_v2()) == expected
        assert canonical(recipe.graph_recipe_manifest_v2()) == expected
    assert len(calls) == 2


def test_mutating_a_returned_manifest_cannot_change_the_memo(tree: Path) -> None:
    original = recipe.graph_recipe_manifest_v2()
    expected = canonical(original)
    original.source_files.clear()
    original.runtime_versions.clear()
    with builder_calls() as calls:
        assert canonical(recipe.graph_recipe_manifest_v2()) == expected
    assert calls == []


def test_new_resolution_after_build_cannot_seed_a_stale_memo(tree: Path) -> None:
    write_module(tree, ROOTS[0], "import packages.arriving\n")
    code = implementation_code("_build_graph_recipe_manifest_v2")
    previous = sys.getprofile()
    mutated = False

    def add_after_build(frame: FrameType, event: str, _arg: object) -> None:
        nonlocal mutated
        if event == "return" and frame.f_code is code and not mutated:
            mutated = True
            write_module(tree, "packages.arriving", "ARRIVED = True\n")

    sys.setprofile(add_after_build)
    try:
        recipe.graph_recipe_manifest_v2()
    finally:
        sys.setprofile(previous)
    with builder_calls() as calls:
        after = recipe.graph_recipe_manifest_v2()
    assert mutated and len(calls) == 1
    assert "packages/arriving.py" in {row.path for row in after.source_files}
    assert canonical(after) == canonical(build_manifest())


def test_mutation_between_cache_hit_checks_forces_a_fresh_build(tree: Path) -> None:
    recipe.graph_recipe_manifest_v2()
    code = implementation_code("_manifest_fingerprint")
    previous = sys.getprofile()
    mutated = False

    def change_after_check(frame: FrameType, event: str, _arg: object) -> None:
        nonlocal mutated
        if event == "return" and frame.f_code is code and not mutated:
            mutated = True
            write_module(tree, ROOTS[0], "CHANGED = True\n")

    sys.setprofile(change_after_check)
    try:
        value = recipe.graph_recipe_manifest_v2()
    finally:
        sys.setprofile(previous)
    assert mutated
    assert canonical(value) == canonical(build_manifest())
    path = ROOTS[0].replace(".", "/") + ".py"
    assert (
        next(row.payload_hash for row in value.source_files if row.path == path)
        == hashlib.sha256(b"CHANGED = True\n").hexdigest()
    )


def test_changed_root_set_invalidates_even_when_an_old_source_self_imports(
    tree: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_module(tree, ROOTS[0], f"import {ROOTS[0]}\n")
    before = recipe.graph_recipe_manifest_v2()
    monkeypatch.setattr(recipe, "_GRAPH_RECIPE_ROOTS", ROOTS[1:])
    with builder_calls() as calls:
        after = recipe.graph_recipe_manifest_v2()
    removed = ROOTS[0].replace(".", "/") + ".py"
    assert len(calls) == 1
    assert removed in {row.path for row in before.source_files}
    assert removed not in {row.path for row in after.source_files}
    assert canonical(after) == canonical(build_manifest())


def test_root_rebind_after_build_cannot_seed_an_old_self_importing_closure(
    tree: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_module(tree, ROOTS[0], f"import {ROOTS[0]}\n")
    code = implementation_code("_build_graph_recipe_manifest_v2")
    previous = sys.getprofile()
    mutated = False

    def change_after_build(frame: FrameType, event: str, _arg: object) -> None:
        nonlocal mutated
        if event == "return" and frame.f_code is code and not mutated:
            mutated = True
            monkeypatch.setattr(recipe, "_GRAPH_RECIPE_ROOTS", ROOTS[1:])

    sys.setprofile(change_after_build)
    try:
        recipe.graph_recipe_manifest_v2()
    finally:
        sys.setprofile(previous)
    with builder_calls() as calls:
        value = recipe.graph_recipe_manifest_v2()
    assert mutated and len(calls) == 1
    assert ROOTS[0].replace(".", "/") + ".py" not in {row.path for row in value.source_files}
    assert canonical(value) == canonical(build_manifest())


@pytest.mark.parametrize("change", ["missing", "replaced"])
def test_prepared_wrapper_drift_keeps_original_fail_closed_behavior(
    tree: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    wrapper = recipe.graph_recipe_prepared_manifest_scope
    if change == "missing":
        monkeypatch.delattr(wrapper, "__wrapped__")
        with pytest.raises(AttributeError, match="__wrapped__"):
            recipe.prepare_graph_recipe_manifest_v2()
    else:
        monkeypatch.setattr(wrapper, "__wrapped__", lambda: None)
        with pytest.raises(
            ValueError, match="research_graph_recipe_prepared_implementation_changed"
        ):
            recipe.prepare_graph_recipe_manifest_v2()


@pytest.mark.parametrize("mutable", [True, False])
def test_mutable_or_unknown_root_values_are_ineligible_for_memo(
    tree: Path,
    monkeypatch: pytest.MonkeyPatch,
    mutable: bool,
) -> None:
    class UnknownString(str):
        pass

    expected = canonical(build_manifest())
    roots = list(ROOTS) if mutable else (UnknownString(ROOTS[0]), *ROOTS[1:])
    monkeypatch.setattr(recipe, "_GRAPH_RECIPE_ROOTS", roots)
    assert implementation("_memo_helpers")() is None
    with builder_calls() as calls:
        assert canonical(recipe.graph_recipe_manifest_v2()) == expected
        assert canonical(recipe.graph_recipe_manifest_v2()) == expected
    assert len(calls) == 2


def test_finite_method_document_is_hashed_without_parsing_it_as_python(tree: Path) -> None:
    write_module(
        tree,
        ROOTS[0],
        "import packages.kernel.decision_hub_kernel.application.perpetual_close_source\n",
    )
    write_module(
        tree,
        "packages.kernel.decision_hub_kernel.application.perpetual_close_source",
        "VALUE = True\n",
    )
    document = (
        tree
        / "docs/design/decision-product-control-2026-10-17/02_DECISION_METHOD_AND_EVALUATION.md"
    )
    document.parent.mkdir(parents=True)
    document.write_bytes(b"# This is not Python syntax\n")
    with builder_calls() as calls:
        recipe.graph_recipe_manifest_v2()
        value = recipe.graph_recipe_manifest_v2()
    assert len(calls) == 1
    relative = document.relative_to(tree).as_posix()
    assert (
        next(row.payload_hash for row in value.source_files if row.path == relative)
        == hashlib.sha256(b"# This is not Python syntax\n").hexdigest()
    )
    document.write_bytes(b"# Changed method bytes\n")
    with builder_calls() as calls:
        after = recipe.graph_recipe_manifest_v2()
    assert len(calls) == 1
    assert canonical(after) != canonical(value)
