"""发现骨架模块缺失或导入时执行了未完成的业务逻辑。"""

from importlib import import_module

import pytest


@pytest.mark.parametrize(
    "module_name",
    [
        "packages.core_v3.errors",
        "packages.core_v3.symbols",
        "packages.core_v3.feature_store.storage",
        "packages.core_v3.feature_store.query",
        "packages.core_v3.forecast.base_rate",
        "packages.core_v3.research.state_machine",
        "packages.core_v3.paper.account",
        "packages.core_v3.evaluation.metrics",
        "packages.core_v3.reporting.snapshot",
    ],
)
def test_core_v3_imports(module_name: str) -> None:
    assert import_module(module_name).__name__ == module_name


@pytest.mark.parametrize("module_name", ["apps.api_v3.main", "apps.worker_v3.main"])
def test_apps_v3_imports(module_name: str) -> None:
    assert import_module(module_name).__name__ == module_name
