"""防止检查入口漏报旧代码导入或继承旧类型抑制项。"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tools.v3_check import check_import_boundaries


@pytest.mark.parametrize(
    "source",
    [
        "import packages.kernel.engine",
        "from packages import kernel",
        "from packages.runtime_adapters import client",
        "from packages.orchestration import runner",
        "from packages.provider_adapters import market",
        "from packages.source_adapters import news",
        "import apps.hub_api.main",
        "from apps import hub_worker",
        "import extensions.dsh",
        "import infra.database",
        "from contracts import report",
        "import migrations.env",
        "from ...kernel import engine",
        'import importlib\nimportlib.import_module("packages.kernel.engine")',
        'from importlib import import_module as load\nload("apps.hub_worker.main")',
        '__import__("packages.provider_adapters.market")',
        'import importlib\nimportlib.import_module(name="packages.kernel.engine")',
        'import importlib\nimportlib.import_module(".kernel", "packages")',
        'from importlib import import_module\nimport_module(".hub_api", package="apps")',
        '__import__(name="packages.kernel.engine")',
        '__import__("packages", fromlist=["kernel"])',
        '__import__("apps", fromlist=("hub_api",))',
        '__import__("packages", fromlist={"kernel"})',
        '__import__("kernel", {"__package__": "packages.core_v3.feature_store"}, level=3)',
    ],
)
def test_rejects_old_imports(tmp_path: Path, source: str) -> None:
    path = tmp_path / "packages/core_v3/feature_store/query.py"
    path.parent.mkdir(parents=True)
    path.write_text(source, encoding="utf-8")

    violations = check_import_boundaries([path], tmp_path)

    assert len(violations) == 1
    assert "packages/core_v3/feature_store/query.py:" in violations[0]


def test_allows_v3_and_library_imports(tmp_path: Path) -> None:
    path = tmp_path / "packages/core_v3/feature_store/query.py"
    path.parent.mkdir(parents=True)
    path.write_text(
        "from .storage import Feature\n"
        "from ..errors import CoreError\n"
        "import sqlite3\n"
        "from apps.api_v3 import main\n",
        encoding="utf-8",
    )

    assert check_import_boundaries([path], tmp_path) == []


def test_syntax_error_is_reported_without_importing(tmp_path: Path) -> None:
    path = tmp_path / "broken.py"
    path.write_text("from packages.kernel import", encoding="utf-8")

    violations = check_import_boundaries([path], tmp_path)

    assert len(violations) == 1
    assert "SyntaxError" in violations[0]


def test_strict_configuration_reports_untyped_code(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    config_path = root / "tools/v3_pyright.json"
    config: dict[str, object] = json.loads(config_path.read_text(encoding="utf-8"))
    config["include"] = ["bad.py"]
    config["venvPath"] = str(root)
    config["executionEnvironments"] = [{"root": str(tmp_path), "extraPaths": [str(root)]}]
    (tmp_path / "pyrightconfig.json").write_text(json.dumps(config), encoding="utf-8")
    (tmp_path / "bad.py").write_text(
        "def bad(value):\n    return value.missing\n", encoding="utf-8"
    )

    result = subprocess.run(
        [sys.executable, "-m", "pyright", "--project", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
        cwd=root,
    )

    assert result.returncode != 0
    assert "reportUnknownParameterType" in result.stdout
    assert "reportUnknownMemberType" in result.stdout


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import packages.kernel\n", "禁止导入"),
        ("import os\n", "F401"),
        ("value: int=1\n", "would be reformatted"),
        ("def bad(value):\n    return value.missing\n", "reportUnknownParameterType"),
    ],
)
def test_command_exits_nonzero_for_failed_checks(
    tmp_path: Path, source: str, expected: str
) -> None:
    root = Path(__file__).resolve().parents[2]
    for directory in (
        "tools",
        "packages/core_v3",
        "apps/api_v3",
        "apps/worker_v3",
        "tests/v3",
        "migrations_v3",
    ):
        (tmp_path / directory).mkdir(parents=True, exist_ok=True)
    for name in ("v3_check.py", "v3_pyright.json"):
        shutil.copyfile(root / "tools" / name, tmp_path / "tools" / name)
    (tmp_path / "pyproject.toml").write_text(
        '[tool.ruff]\nline-length = 100\ntarget-version = "py312"\n'
        '[tool.ruff.lint]\nselect = ["E", "F", "I", "B", "UP"]\n',
        encoding="utf-8",
    )
    (tmp_path / "packages/core_v3/example.py").write_text(source, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(tmp_path / "tools/v3_check.py")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=tmp_path,
        check=False,
    )

    assert result.returncode != 0
    assert expected in result.stdout + result.stderr
