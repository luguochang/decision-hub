"""Process-local admission for bounded CPU/file work; grants no business rights."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager


class HeavyWorkAdmission:
    def __init__(self):
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def admitted(self):
        # FIFO wait precedes publication claim; no Source or lease verdict is cached.
        async with self._lock:
            yield

    async def run_thread(self, function, *args, **kwargs):
        async with self.admitted():
            task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
            cancelled = False
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    cancelled = True
                except BaseException:
                    if not task.done():
                        raise
                    break
            # Retrieve the real native result before releasing admission.
            if cancelled:
                try:
                    task.result()
                except BaseException:
                    pass
                raise asyncio.CancelledError
            return task.result()
