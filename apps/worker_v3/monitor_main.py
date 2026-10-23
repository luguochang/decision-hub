"""独立分钟监控入口；只对显式本地库评估与排队，不运行研究或通知。"""

import argparse
import asyncio
import logging
import signal
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import httpx

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.minute_source import MinuteSource
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.monitoring.worker import MonitorWorker
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.request_queue import RequestStore


def build_worker(db_path: Path) -> MonitorWorker:
    database = db_path.resolve()
    artifacts = ArtifactStore(database, database.parent / "artifacts")
    reports = ReportStore(database, database.parent / "reports")
    cassettes = CassetteStore(database, database.parent / "cassettes")

    def clock() -> datetime:
        return datetime.now(UTC)

    store = MonitorStore(database, artifacts=artifacts, reports=reports, clock=clock)
    source = MinuteSource(
        artifacts, cassettes, lambda: httpx.AsyncHTTPTransport(retries=0, trust_env=False), clock
    )
    return MonitorWorker(store, source, requests=RequestStore(database, clock=clock), clock=clock)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db", type=Path, required=True, help="显式v3数据库；此入口不会激活研究或发送通知"
    )
    args = parser.parse_args(argv)
    worker = build_worker(args.db)
    old_handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}

    def stop(_signal: int, _frame: object) -> None:
        worker.stop()

    try:
        for sig in old_handlers:
            signal.signal(sig, stop)
        asyncio.run(worker.run_forever())
        return 0
    except CoreError as error:
        logging.getLogger(__name__).error(
            "monitor_worker_stopped",
            extra={"error_code": error.code.value, "exception_type": type(error).__name__},
        )
        return 1
    finally:
        for sig, handler in old_handlers.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    raise SystemExit(main())
