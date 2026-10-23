"""默认仅运行本地队列；模型与真实输入采集必须由应用显式注入。"""

from pathlib import Path

from apps.api_v3.config import database_path
from apps.worker_v3.research_scheduler import ResearchScheduler
from packages.core_v3.research.request_queue import RequestStore
from packages.core_v3.research.state_machine import ResearchStore


def create_scheduler(db_path: Path | None = None) -> ResearchScheduler:
    path = db_path or database_path()
    return ResearchScheduler(RequestStore(path), ResearchStore(path))
