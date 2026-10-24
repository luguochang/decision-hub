"""Complete fresh names, including retained trees; no business or speed claim."""

from __future__ import annotations

import os
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest

from packages.kernel.decision_hub_kernel.application import research_graph_binding as binding

INVENTORY_NAME = "_original_inventory"
inventory = cast(Callable[[Path], tuple[str, ...]], getattr(binding, INVENTORY_NAME))


def original_inventory(root: Path) -> tuple[str, ...]:
    # Frozen Main 2844facd original function, independently retained as oracle.
    names: list[str] = []
    for relative, suffixes in (
        ("packages", {".py"}),
        ("contracts/schemas", {".json", ".yaml", ".yml"}),
    ):
        directory = root / relative
        if not directory.exists():
            continue
        pending = [(os.fspath(directory), relative)]
        while pending:
            current, prefix = pending.pop()
            with os.scandir(current) as entries:
                for entry in entries:
                    name = prefix + "/" + entry.name
                    if entry.is_dir(follow_symlinks=False):
                        pending.append((entry.path, name))
                    elif entry.is_file() and os.path.splitext(entry.name)[1] in suffixes:
                        names.append(name)
    return tuple(sorted(names))


def write(root: Path, relative: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"synthetic unrelated file bytes")
    return path


def test_irrelevant_suffixes_do_not_repeat_splitext(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("ignored.txt", "data.bin", "archive.json", "upper.PY", "valid.py", "..py"):
        write(tmp_path, "packages/" + name)
    expected = original_inventory(tmp_path)
    calls: list[str] = []
    split = os.path.splitext

    def count(name: str) -> tuple[str, str]:
        calls.append(name)
        return split(name)

    with monkeypatch.context() as patch:
        patch.setattr(os.path, "splitext", count)
        actual = inventory(tmp_path)
    assert actual == expected == ("packages/valid.py",)
    assert sorted(calls) == ["..py", "valid.py"]


def test_dot_multi_dot_case_nested_and_retained_names_are_complete(tmp_path: Path) -> None:
    names = [
        "packages/.py",
        "packages/..py",
        "packages/...py",
        "packages/a..py",
        "packages/a.py",
        "packages/a.PY",
        "packages/a.py.",
        "packages/dir.py/inside.py",
        "packages/kernel/research_recipe_versions/capsule/original.py",
        "packages/kernel/market_component_versions/capsule/reader.py",
        "contracts/schemas/.json",
        "contracts/schemas/..json",
        "contracts/schemas/a..json",
        "contracts/schemas/a.json",
        "contracts/schemas/a.JSON",
        "contracts/schemas/a.yaml",
        "contracts/schemas/a.yml",
        "contracts/schemas/a.py",
        "contracts/schemas/nested/ok.json",
    ]
    # Win32 strips trailing dots; use the explicit extended path to retain it.
    for name in names:
        if name.endswith("."):
            parent = tmp_path / "packages"
            parent.mkdir(parents=True, exist_ok=True)
            Path("\\\\?\\" + str(parent / "a.py.")).write_bytes(b"synthetic")
        else:
            write(tmp_path, name)
    expected = (
        "contracts/schemas/a..json",
        "contracts/schemas/a.json",
        "contracts/schemas/a.yaml",
        "contracts/schemas/a.yml",
        "contracts/schemas/nested/ok.json",
        "packages/a..py",
        "packages/a.py",
        "packages/dir.py/inside.py",
        "packages/kernel/market_component_versions/capsule/reader.py",
        "packages/kernel/research_recipe_versions/capsule/original.py",
    )
    assert inventory(tmp_path) == original_inventory(tmp_path) == expected


def test_new_removed_and_renamed_names_are_observed_on_every_call(tmp_path: Path) -> None:
    first = write(tmp_path, "packages/first.py")
    assert inventory(tmp_path) == ("packages/first.py",)
    added = write(tmp_path, "packages/new/deep/added.py")
    assert (
        inventory(tmp_path)
        == original_inventory(tmp_path)
        == (
            "packages/first.py",
            "packages/new/deep/added.py",
        )
    )
    first.unlink()
    added.rename(added.with_name("renamed.py"))
    assert inventory(tmp_path) == original_inventory(tmp_path) == ("packages/new/deep/renamed.py",)
    (tmp_path / "packages/new").rename(tmp_path / "packages/moved")
    assert (
        inventory(tmp_path) == original_inventory(tmp_path) == ("packages/moved/deep/renamed.py",)
    )


def test_real_file_alias_and_directory_junction_keep_lexical_names(tmp_path: Path) -> None:
    import _winapi

    source = write(tmp_path, "packages/source.py")
    os.link(source, tmp_path / "packages/file_alias.py")
    target = tmp_path / "external_target"
    write(target, "inside.py")
    link = tmp_path / "packages/alias"
    _winapi.CreateJunction(str(target), str(link))
    try:
        assert (
            inventory(tmp_path)
            == original_inventory(tmp_path)
            == (
                "packages/alias/inside.py",
                "packages/file_alias.py",
                "packages/source.py",
            )
        )
    finally:
        os.rmdir(link)


@dataclass
class ProbeEntry:
    name: str
    fail_at: str | None
    error: OSError
    calls: list[str] = field(default_factory=list)
    path: str = "unused"

    def is_dir(self, *, follow_symlinks: bool = True) -> bool:
        assert follow_symlinks is False
        self.calls.append("is_dir")
        if self.fail_at == "is_dir":
            raise self.error
        return False

    def is_file(self) -> bool:
        self.calls.append("is_file")
        if self.fail_at == "is_file":
            raise self.error
        return False


@pytest.mark.parametrize("fail_at", [None, "is_dir", "is_file"])
def test_metadata_order_and_errors_on_irrelevant_names_stay_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fail_at: str | None,
) -> None:
    (tmp_path / "packages").mkdir()
    error = PermissionError("synthetic-metadata-denied")
    entry = ProbeEntry("irrelevant.bin", fail_at, error)

    @contextmanager
    def entries(_path: object) -> Generator[Iterator[ProbeEntry]]:
        yield iter([entry])

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", entries)
        for function in (original_inventory, inventory):
            entry.calls.clear()
            if fail_at is None:
                assert function(tmp_path) == ()
            else:
                with pytest.raises(PermissionError) as captured:
                    function(tmp_path)
                assert captured.value is error
            assert entry.calls == (["is_dir"] if fail_at == "is_dir" else ["is_dir", "is_file"])


@pytest.mark.parametrize("phase", ["open", "exit"])
def test_scandir_open_or_exit_errors_propagate_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
) -> None:
    (tmp_path / "packages").mkdir()
    error = OSError("synthetic-scandir-" + phase)

    @contextmanager
    def entries(_path: object) -> Generator[Iterator[ProbeEntry]]:
        if phase == "open":
            raise error
        yield iter([])
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", entries)
        for function in (original_inventory, inventory):
            with pytest.raises(OSError) as captured:
                function(tmp_path)
            assert captured.value is error


def test_absent_roots_return_the_original_empty_inventory(tmp_path: Path) -> None:
    assert inventory(tmp_path) == original_inventory(tmp_path) == ()
