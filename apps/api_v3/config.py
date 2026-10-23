"""API 与 worker 共享的新链路库位置；读取配置本身不打开数据库。"""

import os
from pathlib import Path

from packages.core_v3.feature_store.storage import DEFAULT_DB_PATH


def database_path() -> Path:
    configured = os.environ.get("DECISION_HUB_V3_DB")
    return Path(configured).resolve() if configured else DEFAULT_DB_PATH
