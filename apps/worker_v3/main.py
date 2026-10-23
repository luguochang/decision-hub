"""独立 worker 只消费已受理请求；正常退出先停止领取并排空当前工作。"""

import asyncio
import signal

from apps.worker_v3.research_scheduler import ResearchScheduler
from apps.worker_v3.runtime import open_runtime


async def serve(scheduler: ResearchScheduler, stop: asyncio.Event) -> None:
    while not stop.is_set():
        result = await scheduler.run_once()
        if result is None:
            try:
                await asyncio.wait_for(stop.wait(), timeout=1)
            except TimeoutError:
                pass


async def _main() -> None:
    stop = asyncio.Event()
    previous = {kind: signal.getsignal(kind) for kind in (signal.SIGINT, signal.SIGTERM)}
    for kind in previous:
        signal.signal(kind, lambda _signum, _frame: stop.set())
    try:
        print("研究工作进程已启动；未配置的阶段将明确等待，不调用真实模型。")
        async with open_runtime() as scheduler:
            await serve(scheduler, stop)
    finally:
        for kind, handler in previous.items():
            signal.signal(kind, handler)


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
