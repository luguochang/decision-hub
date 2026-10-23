"""真实 SQLite、HTTP 原文录制、合成原生 DSH 串联正式装配，不代表实网验收。"""

from pathlib import Path
from uuid import uuid4

from apps.worker_v3.runtime import open_runtime
from apps.worker_v3.runtime_config import RuntimeConfig
from packages.core_v3.reporting.report_builder import report_view
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.request_queue import RequestStatus
from packages.core_v3.research.state_machine import ResearchStage, ResearchState

from .test_market_runtime_support import RuntimeBackend, TickClock
from .test_public_inputs_support import SYMBOL, PublicBackend


async def test_all_six_stages_publish_then_reopen_without_any_collection_or_prompt(
    db_path: Path,
) -> None:
    public, native, clock = PublicBackend(), RuntimeBackend(), TickClock()
    config = RuntimeConfig(db_path, launch_url="http://127.0.0.1:4848/?token=synthetic")
    request_id = str(uuid4())
    async with open_runtime(
        config, transport_factory=public.transport, connection=native, clock=clock
    ) as scheduler:
        scheduler.requests.enqueue(request_id, SYMBOL, "4h")
        result = await scheduler.run_once()
        assert result is not None and result.status is RequestStatus.SETTLED
        assert result.error_code is None
        run = scheduler.runs.get_run(request_id)
        assert run is not None and run.state is ResearchState.PUBLISHED
        assert run.stage is ResearchStage.DONE
        assert len(native.prompts) == 5 and len(native.history) == 5
        assert run.as_of > clock.current.replace(microsecond=0)
        stored = ReportStore(db_path).get_published(str(run.checkpoint["report_id"]))
        assert stored is not None and report_view(stored).review.verdict == "approve"
        assert stored.snapshot.body.run.as_of == run.as_of
        policy = config.policy_path.read_bytes()
    counts = len(public.requests), len(native.prompts)
    async with open_runtime(
        config, transport_factory=public.transport, connection=native, clock=clock
    ) as reopened:
        assert await reopened.run_once() is None
        assert config.policy_path.read_bytes() == policy
        assert reopened.runs.get_run(request_id) == run
    assert counts == (len(public.requests), len(native.prompts))
