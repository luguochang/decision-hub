"""Observe local clock catch-up without consuming future source timestamps."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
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


async def observe_source_clock(
    snapshots: Sequence[PositioningSnapshotV1],
    *,
    clock: Callable[[], datetime],
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> dict[str, Any]:
    before = clock()
    if before.utcoffset() is None:
        raise ValueError("positioning_source_clock_timezone_required")
    targets, originals, gaps = _targets(snapshots, before)
    target = max(targets) if targets else None
    requested = (target - before).total_seconds() if target is not None else 0.0
    if requested:
        try:
            await asyncio.wait_for(sleep(requested), timeout=SOURCE_TIME_LEAD_TOLERANCE_SECONDS)
        except Exception as error:
            # Caller cancellation propagates; ordinary wait failures remain explicit unknown.
            gaps.append("positioning_source_clock_wait_failed:" + type(error).__name__)
    after = clock()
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
        clock_advanced_seconds=(after - before).total_seconds(),
        wait_limit_seconds=SOURCE_TIME_LEAD_TOLERANCE_SECONDS,
        sources=originals,
        gaps=gaps,
    )
