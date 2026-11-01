"""Observe local clock catch-up without consuming future source timestamps."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from time import monotonic as _monotonic
from typing import Any

from ..ports.positioning import SOURCE_TIME_LEAD_TOLERANCE_SECONDS, PositioningSnapshotV1


def _targets(
    snapshots: Sequence[PositioningSnapshotV1], now: datetime
) -> tuple[list[datetime], list[dict[str, Any]], list[str]]:
    targets, originals, gaps = [], [], []
    for row in snapshots:
        if row.status != "ok":
            continue
        if row.fetched_at > now:
            gaps.append("positioning_source_clock_future_receipt:" + row.venue + ":" + row.metric)
            continue
        end = row.period_end
        if end is None or end <= now:
            continue
        originals.append(
            dict(
                venue=row.venue,
                metric=row.metric,
                raw_sha256=row.raw_sha256,
                fetched_at=row.fetched_at.isoformat(),
                period_end=end.isoformat(),
            )
        )
        limit = SOURCE_TIME_LEAD_TOLERANCE_SECONDS
        if (
            0 <= (end - row.fetched_at).total_seconds() <= limit
            and (end - now).total_seconds() <= limit
        ):
            targets.append(end)
        else:
            gaps.append(
                "positioning_source_clock_lead_exceeds_limit:" + row.venue + ":" + row.metric
            )
    return targets, originals, gaps


class PositioningClockDueError(ValueError):
    def __init__(
        self,
        *,
        target: datetime,
        before: datetime,
        after: datetime,
        gaps: list[str],
        waits: list[float],
        limit: float = 300,
    ) -> None:
        self.clock_wait_details = dict(
            target=target.isoformat(),
            before=before.isoformat(),
            after=after.isoformat(),
            gaps=list(gaps),
            wait_requests_seconds=list(waits),
            wait_limit_seconds=limit,
        )
        super().__init__(
            "positioning_runtime_clock_not_due:"
            + json.dumps(self.clock_wait_details, sort_keys=True, separators=(",", ":"))
        )


async def wait_until_clock(
    target: datetime,
    *,
    clock: Callable[[], datetime],
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    max_wait_seconds: float = 30,
    monotonic: Callable[[], float] = _monotonic,
) -> tuple[datetime, list[str], list[float]]:
    after, waits, gaps = clock(), [], []
    stagnant, minimum = 0, 0.001
    deadline = monotonic() + max_wait_seconds
    for _ in range(64):
        if after.utcoffset() is None or target.utcoffset() is None:
            raise ValueError("positioning_clock_timezone_required")
        if after >= target:
            break
        remaining = (
            min(max_wait_seconds - sum(waits), deadline - monotonic())
            if waits
            else (max_wait_seconds)
        )
        if remaining <= 0:
            gaps.append("positioning_clock_wait_budget_exhausted")
            break
        delay = min(max((target - after).total_seconds(), minimum), remaining)
        waits.append(delay)
        try:
            await asyncio.wait_for(sleep(delay), timeout=remaining)
        except Exception as error:
            gaps.append("positioning_clock_wait_failed:" + type(error).__name__)
            after = clock()
            break
        observed = clock()
        if observed < after:
            gaps.append("positioning_clock_regressed")
            after = observed
            break
        if observed == after:
            stagnant += 1
            if delay <= 0.05 and stagnant <= 3:
                minimum = min(0.02, 0.005 * (2 ** (stagnant - 1)))
                continue
            gaps.append("positioning_clock_wait_no_progress")
            break
        stagnant, minimum = 0, 0.001
        after = observed
    else:
        gaps.append("positioning_clock_wait_recheck_limit")
    return after, gaps, waits


async def observe_source_clock(
    snapshots: Sequence[PositioningSnapshotV1],
    *,
    clock: Callable[[], datetime],
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    monotonic: Callable[[], float] = _monotonic,
) -> dict[str, Any]:
    before = clock()
    if before.utcoffset() is None:
        raise ValueError("positioning_source_clock_timezone_required")
    targets, originals, gaps = _targets(snapshots, before)
    target = max(targets) if targets else None
    requested = (target - before).total_seconds() if target is not None else 0.0
    waits: list[float] = []
    after = clock()
    if target is not None:
        after, errors, waits = await wait_until_clock(
            target,
            clock=clock,
            sleep=sleep,
            max_wait_seconds=SOURCE_TIME_LEAD_TOLERANCE_SECONDS,
            monotonic=monotonic,
        )
        gaps.extend(errors)
    if after.utcoffset() is None:
        raise ValueError("positioning_source_clock_timezone_required")
    if after < before:
        gaps.append("positioning_source_clock_regressed")
    if target is not None and after < target:
        gaps.append("positioning_source_clock_not_caught_up")
    status = "unknown" if gaps else "caught_up" if requested else "not_needed"
    return dict(
        status=status,
        as_of=after.isoformat(),
        before=before.isoformat(),
        target=target.isoformat() if target else None,
        requested_wait_seconds=requested,
        wait_requests_seconds=waits,
        clock_advanced_seconds=(after - before).total_seconds(),
        wait_limit_seconds=SOURCE_TIME_LEAD_TOLERANCE_SECONDS,
        sources=originals,
        gaps=gaps,
    )
