"""集中检查新链路，避免继承旧工程的类型诊断豁免。"""

import ast
import subprocess
import sys
from collections.abc import Iterable
from importlib.util import resolve_name
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCOPES = (
    "packages/core_v3",
    "apps/api_v3",
    "apps/worker_v3",
    "tests/v3",
    "migrations_v3",
    "tools/v3_check.py",
)
FORBIDDEN = (
    "packages.kernel",
    "packages.runtime_adapters",
    "packages.orchestration",
    "packages.provider_adapters",
    "packages.source_adapters",
    "extensions",
    "infra",
    "contracts",
    "migrations",
)


def _forbidden(name: str) -> bool:
    return name.startswith("apps.hub_") or any(
        name == prefix or name.startswith(prefix + ".") for prefix in FORBIDDEN
    )


def _dynamic_names(tree: ast.AST) -> set[str]:
    names = {"__import__", "importlib.import_module"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(
                f"{alias.asname}.import_module"
                for alias in node.names
                if alias.name == "importlib" and alias.asname
            )
        elif isinstance(node, ast.ImportFrom) and node.module == "importlib":
            names.update(
                alias.asname or alias.name for alias in node.names if alias.name == "import_module"
            )
    return names


def _argument(node: ast.Call, position: int, name: str) -> ast.expr | None:
    if len(node.args) > position:
        return node.args[position]
    return next((keyword.value for keyword in node.keywords if keyword.arg == name), None)


def _string(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _dynamic_imports(node: ast.Call, dynamic_names: set[str]) -> list[str]:
    function = ast.unparse(node.func)
    module = _string(_argument(node, 0, "name"))
    if function not in dynamic_names or module is None:
        return []
    if function == "__import__":
        level = _argument(node, 4, "level")
        if isinstance(level, ast.Constant) and isinstance(level.value, int) and level.value > 0:
            globals_arg = _argument(node, 1, "globals")
            package = None
            if isinstance(globals_arg, ast.Dict):
                package = next(
                    (
                        _string(value)
                        for key, value in zip(globals_arg.keys, globals_arg.values, strict=True)
                        if _string(key) == "__package__"
                    ),
                    None,
                )
            if package is None:
                return []
            module = "." * level.value + module
        else:
            package = None
        fromlist = _argument(node, 3, "fromlist")
    else:
        package = _string(_argument(node, 1, "package"))
        fromlist = None
    if module.startswith("."):
        if package is None:
            return []
        try:
            module = resolve_name(module, package)
        except (ImportError, ValueError):
            return []
    names = [module]
    if isinstance(fromlist, (ast.List, ast.Tuple, ast.Set)):
        names.extend(f"{module}.{name}" for item in fromlist.elts if (name := _string(item)))
    return names


def _imported_names(node: ast.AST, package: str, dynamic_names: set[str]) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        module = node.module or ""
        if node.level:
            try:
                module = resolve_name("." * node.level + module, package)
            except (ImportError, ValueError):
                return []  # Pyright separately rejects relative imports outside the package.
        return [module, *(f"{module}.{alias.name}" for alias in node.names)]
    if isinstance(node, ast.Call):
        return _dynamic_imports(node, dynamic_names)
    return []


def check_import_boundaries(paths: Iterable[Path], root: Path) -> list[str]:
    violations: list[str] = []
    for path in sorted(paths):
        relative = path.relative_to(root)
        try:
            tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        except SyntaxError as error:
            violations.append(f"{relative.as_posix()}:{error.lineno}: SyntaxError: {error.msg}")
            continue
        package = ".".join(relative.parent.parts)
        dynamic_names = _dynamic_names(tree)
        for node in ast.walk(tree):
            forbidden = sorted(
                {name for name in _imported_names(node, package, dynamic_names) if _forbidden(name)}
            )
            if forbidden:
                line = getattr(node, "lineno", 1)
                violations.append(f"{relative.as_posix()}:{line}: 禁止导入 {', '.join(forbidden)}")
    return violations


def main() -> int:
    if sys.version_info[:2] != (3, 12):
        print("请使用 Python 3.12 的 .venv 运行检查。", flush=True)
        return 1
    paths = [ROOT / scope for scope in SCOPES]
    files = [file for path in paths for file in (path.rglob("*.py") if path.is_dir() else [path])]
    violations = check_import_boundaries(files, ROOT)
    if violations:
        print("\n".join(violations), flush=True)
        return 1
    print(f"导入边界通过：{len(files)} 个 Python 文件。", flush=True)
    commands = (
        ("Ruff lint", [sys.executable, "-m", "ruff", "check", *SCOPES]),
        ("Ruff format", [sys.executable, "-m", "ruff", "format", "--check", *SCOPES]),
        (
            "Pyright strict",
            [
                sys.executable,
                "-m",
                "pyright",
                "--project",
                "tools/v3_pyright.json",
                "--pythonpath",
                sys.executable,
                "--pythonversion",
                "3.12",
                "--stats",
            ],
        ),
    )
    for label, command in commands:
        print(f"运行 {label}...", flush=True)
        result = subprocess.run(command, cwd=ROOT, check=False)
        if result.returncode:
            return result.returncode
    print("v3 检查通过。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
