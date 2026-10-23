"""v3 Worker 启动骨架；阶段调度在 Phase 1 实现。"""

import asyncio


async def _main() -> None:
    print("Worker v3 starting...")
    await asyncio.sleep(1)


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
