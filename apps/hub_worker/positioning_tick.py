"""Five-minute normal-lane installer and finite public-only observation CLI."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from packages.kernel.decision_hub_kernel.application.positioning_live import PositioningLiveSampler
from packages.kernel.decision_hub_kernel.application.positioning_runtime import (
    PositioningMonitorRuntime,
    PositioningRuntimeStore,
)
from packages.kernel.decision_hub_kernel.persistence.db import Database

log = logging.getLogger(__name__)


def tick_report(runtime: Any, count: int) -> dict[str, Any]:
    store = getattr(runtime, "store", None)
    record = store.record() if store is not None else None
    rows = record["instruments"] if record else []
    statuses = [metric["status"] for row in rows for metric in row["metrics"]]
    status = "completed"
    if statuses and all(value == "error" for value in statuses):
        status = "unavailable"
    elif any(value != "ok" for value in statuses):
        status = "partial"
    return dict(
        status=status,
        evaluations=count,
        source_errors={row["symbol"]: row.get("gaps", []) for row in rows},
    )


def build_runtime(database: Database, root: Path) -> PositioningMonitorRuntime:
    sampler = PositioningLiveSampler(
        root=root,
        history_root=Path(
            os.getenv("DECISION_HUB_POSITIONING_HISTORY_ROOT", "D:/DH-positioning-data")
        ),
    )
    return PositioningMonitorRuntime(
        database, PositioningRuntimeStore(root), sampler, model_info=sampler.model_info
    )


def install_positioning_on_realtime(
    realtime: Any,
    database: Database,
    *,
    runtime: Any = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> Any:
    if os.getenv("DECISION_HUB_POSITIONING_ENABLED") != "1":
        return None
    scheduler = realtime.scheduler
    if getattr(scheduler, "_positioning_runtime", None) is not None:
        raise ValueError("positioning_realtime_already_bound")
    owned = runtime or build_runtime(
        database, Path(os.getenv("DECISION_HUB_POSITIONING_ROOT", "D:/DH-positioning-runtime"))
    )
    original = scheduler.risk_enhancement_tick
    last_started: float | None = None
    lock = asyncio.Lock()

    async def combined() -> int:
        nonlocal last_started
        count = 0
        async with lock:
            now = monotonic()
            if last_started is None or now - last_started >= 300:
                last_started = now
                try:
                    count = await owned.tick()
                    scheduler._positioning_last_report = tick_report(owned, count)
                except Exception as error:
                    scheduler._positioning_last_report = dict(
                        status="failed", error=type(error).__name__
                    )
                    log.exception("positioning_tick_failed")
                finally:
                    last_started = monotonic()
        return count + (await original() if original is not None else 0)

    scheduler.risk_enhancement_tick = combined
    scheduler._positioning_runtime = owned
    return owned


async def observe(
    runtime: Any,
    *,
    duration: float,
    interval: float,
    root: Path,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Any] = asyncio.sleep,
) -> dict[str, Any]:
    started, ticks = monotonic(), 0
    due = started
    root.mkdir(parents=True, exist_ok=True)
    while True:
        await sleep(max(0, due - monotonic()))
        at = datetime.now(UTC).isoformat()
        record: dict[str, Any]
        try:
            count = await runtime.tick()
            record = dict(at=at, **tick_report(runtime, count))
        except Exception as error:
            record = dict(at=at, status="failed", error=type(error).__name__)
        record["elapsed_seconds"] = monotonic() - started
        with (root / "ticks.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, allow_nan=False) + "\n")
        print(json.dumps(record), flush=True)
        ticks += 1
        if monotonic() - started >= duration:
            break
        due = monotonic() + interval
    return dict(ticks=ticks, elapsed_seconds=monotonic() - started)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--duration-seconds", type=float, default=3600)
    parser.add_argument("--interval-seconds", type=float, default=300)
    args = parser.parse_args()
    root, database = args.root.resolve(), args.database.resolve()
    if (
        root.drive.upper() != "D:"
        or database.drive.upper() != "D:"
        or not database.is_relative_to(root)
        or database.exists()
    ):
        parser.error("explicit_new_D_database_within_root_required")
    if args.duration_seconds < 0 or args.interval_seconds < 300:
        parser.error("duration_nonnegative_and_interval_at_least_300_required")
    root.mkdir(parents=True, exist_ok=True)
    database.parent.mkdir(parents=True, exist_ok=True)
    db = Database("sqlite+pysqlite:///" + database.as_posix())
    try:
        db.create_all()
        result = asyncio.run(
            observe(
                build_runtime(db, root),
                duration=args.duration_seconds,
                interval=args.interval_seconds,
                root=root,
            )
        )
        print(json.dumps(result), flush=True)
    except KeyboardInterrupt:
        return 130
    finally:
        db.engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
