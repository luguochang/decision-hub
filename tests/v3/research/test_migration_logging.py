"""嵌入式迁移不能关闭既有研究连接器的审计日志。"""

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config


def test_migration_preserves_existing_audit_logger(tmp_path: Path) -> None:
    logger = logging.getLogger("decision_hub_v3.synthetic_existing_log")
    original = logger.disabled
    logger.disabled = False
    try:
        root = Path(__file__).resolve().parents[3]
        config = Config(str(root / "migrations_v3" / "alembic.ini"))
        config.set_main_option(
            "sqlalchemy.url", f"sqlite+pysqlite:///{tmp_path.as_posix()}/db.sqlite3"
        )
        command.upgrade(config, "head")
        assert logger.disabled is False
    finally:
        logger.disabled = original
