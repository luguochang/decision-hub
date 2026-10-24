"""通知独立进程循环；普通停机等待当前发送保存，不取消它。"""

import asyncio
import time
from collections.abc import Awaitable, Callable

from packages.core_v3.monitoring.notifier import Notifier
from packages.core_v3.research.run_lock import run_lock

LEADER_KEY = "worker:monitor-notifications:v1"


class NotificationWorker:
    def __init__(
        self,
        notifier: Notifier,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        self.notifier, self.sleep, self.monotonic = notifier, sleep, monotonic
        self.stopping = False

    def stop(self) -> None:
        self.stopping = True

    async def run_forever(self) -> None:
        with run_lock(self.notifier.store.db_path, LEADER_KEY):
            while not self.stopping:
                await self.notifier.dispatch_once(limit=1)
                deadline = self.monotonic() + 5
                while not self.stopping and self.monotonic() < deadline:
                    await self.sleep(min(1, max(0, deadline - self.monotonic())))
