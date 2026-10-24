"""Lexical source paths against the original oracle; no DB, network or timing."""

from __future__ import annotations

import sys
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import CodeType, FrameType, FunctionType
from typing import cast

import pytest

from packages.kernel.decision_hub_kernel.application import research_graph_recipe as recipe


def helper() -> Callable[[Path, Path], str]:
    value = getattr(recipe, "_source_path_text", None)
    assert callable(value), "Q030 lexical helper is missing"
    return cast(Callable[[Path, Path], str], value)


def implementation(name: str) -> FunctionType:
    return cast(FunctionType, getattr(recipe, name))


def outcome(operation: Callable[[], str]) -> tuple[str, str]:
    try:
        return "returned", operation()
    except (ValueError, TypeError, AttributeError) as error:
        return type(error).__name__, str(error)


@contextmanager
def calls_to(code: CodeType) -> Generator[list[int]]:
    calls: list[int] = []
    previous = sys.getprofile()

    def observe(frame: FrameType, event: str, _arg: object) -> None:
        if event == "call" and frame.f_code is code:
            calls.append(1)

    sys.setprofile(observe)
    try:
        yield calls
    finally:
        sys.setprofile(previous)


@pytest.mark.parametrize(
    ("path", "root"),
    [
        ("D:/Root/Case/File.py", "D:/Root"),
        ("D:/Root/Case/File.py", "d:/ROOT/case"),
        ("D:/Root", "d:/ROOT"),
        ("D:/Rooted/File.py", "D:/Root"),
        ("D:/Root/File.py", "E:/Root"),
        ("D:/Root/File.py", "D:/"),
        ("D:/", "D:/"),
        ("//server/share/Root/Case.py", "//SERVER/SHARE/root"),
        ("//server/share/Root/Case.py", "//server/share/"),
        ("//server/share/", "//server/share/"),
        ("//server/sharex/Root/Case.py", "//server/share/"),
        ("D:/Root/../Case.py", "D:/Root"),
        ("D:/Root/../Case.py", "D:/Root/.."),
        ("D:/Root/Case.py", "D:/Root/.."),
        ("D:/Root/./Case.py", "D:/Root"),
        ("D:/Straße/Case.py", "D:/STRASSE"),
        ("D:/İ/Case.py", "d:/i̇"),
        ("D:/Σ/Case.py", "d:/ς"),
        ("D:/Σ/Case.py", "d:/σ"),
        ("Root/Case.py", "Root"),
        ("Root/../Case.py", "Root"),
        ("Rooted/Case.py", "Root"),
        ("Root/Case.py", ""),
        ("", ""),
        ("D:/Root/Case.py", ""),
        ("Root/Case.py", "D:/Root"),
        ("D:Root/Case.py", "D:Root"),
        ("D:Root/Case.py", "D:/Root"),
    ],
)
def test_native_path_text_matches_original_oracle(path: str, root: str) -> None:
    source, base = Path(path), Path(root)
    expected = outcome(lambda: source.relative_to(base).as_posix())
    assert outcome(lambda: helper()(source, base)) == expected


def test_source_resolution_avoids_relative_construction_but_resolves_every_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "Case/File.py"
    target.parent.mkdir()
    target.write_text("VALUE = 1\n", encoding="utf-8")
    observed: list[str] = []

    def selected(name: str) -> Path:
        observed.append(name)
        return target

    monkeypatch.setattr(recipe, "_ROOT", tmp_path)
    monkeypatch.setattr(recipe, "_module_file", selected)
    resolution = cast(
        Callable[[str], tuple[str, str | None, str | None]], implementation("_source_resolution")
    )
    relative_code = cast(FunctionType, Path.relative_to).__code__
    resolve_code = cast(FunctionType, Path.resolve).__code__
    with calls_to(relative_code) as relative_calls:
        first = resolution("chosen.module")
        second = resolution("chosen.module")
    with calls_to(resolve_code) as resolve_calls:
        third = resolution("chosen.module")
        fourth = resolution("chosen.module")
    assert (
        first
        == second
        == third
        == fourth
        == ("chosen.module", "Case/File.py", str(target.resolve(strict=True)))
    )
    assert observed == ["chosen.module"] * 4
    assert relative_calls == []
    assert resolve_calls == [1, 1]


def test_resolution_none_and_missing_file_keep_original_behavior(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolution = cast(
        Callable[[str], tuple[str, str | None, str | None]], implementation("_source_resolution")
    )

    def absent(_name: str) -> None:
        return None

    def missing(_name: str) -> Path:
        return tmp_path / "not-created.py"

    monkeypatch.setattr(recipe, "_ROOT", tmp_path)
    monkeypatch.setattr(recipe, "_module_file", absent)
    assert resolution("missing.module") == ("missing.module", None, None)
    monkeypatch.setattr(recipe, "_module_file", missing)
    with pytest.raises(FileNotFoundError):
        resolution("missing.module")


@pytest.mark.parametrize("method", ["relative_to", "as_posix", "with_segments", "parents", "parts"])
def test_replaced_path_methods_are_not_silently_bypassed(
    method: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, root = tmp_path / "Case/File.py", tmp_path
    selected = helper()
    error = ValueError("controlled-method-replacement")

    def relative(_self: Path, _other: Path) -> Path:
        return Path("Controlled/Output")

    def posix(_self: Path) -> str:
        return "controlled-output"

    def segments(_self: Path, *_parts: object) -> Path:
        raise error

    def parents(_self: Path) -> tuple[Path, ...]:
        raise error

    def parts(_self: Path) -> tuple[str, ...]:
        return ("fabricated", "components")

    replacement: object = {
        "relative_to": relative,
        "as_posix": posix,
        "with_segments": segments,
        "parents": property(parents),
        "parts": property(parts),
    }[method]
    with monkeypatch.context() as patch:
        patch.setattr(Path, method, replacement)
        expected = outcome(lambda: source.relative_to(root).as_posix())
        actual = outcome(lambda: selected(source, root))
    assert actual == expected


def test_foreign_types_and_custom_subclass_use_original_method(tmp_path: Path) -> None:
    selected = helper()
    for source, root in [
        (PureWindowsPath("D:/Root/Case.py"), PureWindowsPath("d:/Root")),
        (PurePosixPath("/Root/Case.py"), PurePosixPath("/Root")),
        (PurePosixPath("/Root/Case.py"), PureWindowsPath("D:/Root")),
    ]:
        expected = outcome(lambda source=source, root=root: source.relative_to(root).as_posix())
        assert (
            outcome(lambda source=source, root=root: selected(cast(Path, source), cast(Path, root)))
            == expected
        )

    class ForeignPath(type(Path())):
        def relative_to(self, *_other: object, **_keywords: object) -> Path:
            raise ValueError("custom-subclass-original-method")

    source = ForeignPath(tmp_path / "Case.py")
    assert outcome(lambda: selected(source, tmp_path)) == outcome(
        lambda: source.relative_to(tmp_path).as_posix()
    )


def test_helper_and_original_path_methods_participate_in_memo_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    selected = helper()
    helpers = cast(Callable[[], object], implementation("_memo_helpers"))
    same = cast(Callable[[object, object], bool], implementation("_same_memo_helpers"))
    before = helpers()
    assert before is not None
    assert same(before, helpers())

    def replaced(path: Path, root: Path) -> str:
        return selected(path, root)

    def posix(_self: Path) -> str:
        return "controlled-output"

    with monkeypatch.context() as patch:
        patch.setattr(recipe, "_source_path_text", replaced)
        assert not same(before, helpers())
    with monkeypatch.context() as patch:
        patch.setattr(Path, "as_posix", posix)
        assert not same(before, helpers())


def test_replaced_is_relative_to_preserves_original_exception_and_memo_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    selected = helper()
    helpers = cast(Callable[[], object], implementation("_memo_helpers"))
    same = cast(Callable[[object, object], bool], implementation("_same_memo_helpers"))
    before = helpers()
    source = tmp_path / "Case/File.py"

    def unrelated(_self: Path, _other: Path) -> bool:
        return False

    with monkeypatch.context() as patch:
        patch.setattr(Path, "is_relative_to", unrelated)
        expected = outcome(lambda: source.relative_to(tmp_path).as_posix())
        actual = outcome(lambda: selected(source, tmp_path))
        identity_changed = not same(before, helpers())
    assert expected[0] == "ValueError"
    assert actual == expected
    assert identity_changed
