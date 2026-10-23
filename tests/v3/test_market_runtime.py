"""运行装配测试只使用临时库，不启动 Host 或真实模型。"""

from pathlib import Path
from uuid import uuid4

from apps.worker_v3.runtime import open_runtime
from apps.worker_v3.runtime_config import RuntimeConfig
from packages.core_v3.research.request_queue import RequestStatus
from packages.core_v3.research.state_machine import ResearchStage


async def test_no_launch_url_keeps_explicit_waiting(db_path: Path) -> None:
    async with open_runtime(RuntimeConfig(db_path)) as scheduler:
        request_id = str(uuid4())
        scheduler.requests.enqueue(request_id, "BTC-USDT-PERP", "4h")
        result = await scheduler.run_once()
        assert result is not None and result.status is RequestStatus.WAITING
        assert result.error_reason == "runtime_not_configured"
        assert scheduler.runs.get_run(request_id) is None
        assert not (db_path.parent / "config").exists()


async def test_explicit_runtime_assembles_all_six_same_database_stages(db_path: Path) -> None:
    config = RuntimeConfig(db_path, launch_url="http://127.0.0.1:4848/?token=synthetic")
    async with open_runtime(config) as scheduler:
        assert scheduler.runner is not None
        assert set(scheduler.runner.handlers) == {
            ResearchStage.PREPARE,
            ResearchStage.EVIDENCE,
            ResearchStage.FORECAST,
            ResearchStage.PLAN,
            ResearchStage.REVIEW,
            ResearchStage.PUBLISH,
        }
        assert scheduler.requests.db_path == scheduler.runs.db_path == db_path.resolve()
        assert scheduler.prepare_inputs is not None
        assert config.policy_path.is_file()
