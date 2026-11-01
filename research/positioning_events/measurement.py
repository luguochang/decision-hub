"""Offline BTC eight-hour RV / matched non-event RV; never acquire prices.

Executor choices frozen before measurement: sqrt(sum(log minute returns squared)),
[-4h,+4h]; controls +/-1..4 weeks, same UTC minute and weekday; exclude any
known catalog release within eight hours of a control center. At least three
complete controls per event and twelve usable events per family. S >=1.50,
A >=1.15, else B. Ratios are equally weighted across events, not returns.
Other uncatalogued news remains an explicit confounder, not a causal estimate.
"""

import csv
import math
from collections import Counter
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from packages.kernel.decision_hub_kernel.application.positioning_event_cards import timestamp
from packages.kernel.decision_hub_kernel.application.positioning_event_catalog import (
    grade_from_measurement,
)


def measured_grade(ratio: float | None, sample_count: int) -> str | None:
    return grade_from_measurement(ratio, sample_count)


@lru_cache(maxsize=64)
def _prices(root: Path, day: str) -> dict[datetime, float]:
    path = root / f"{day}.csv"
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8", newline="") as stream:
        return {timestamp(row["period_end"]): float(row["close"]) for row in csv.DictReader(stream)}


def window(root: Path, center: datetime) -> tuple[float, float] | None:
    start, end = center - timedelta(hours=4), center + timedelta(hours=4)
    prices = {}
    day = start.date()
    while day <= end.date():
        prices.update(_prices(root, day.isoformat()))
        day += timedelta(days=1)
    sequence = [prices.get(start + timedelta(minutes=i)) for i in range(481)]
    if any(v is None or v <= 0 or not math.isfinite(v) for v in sequence):
        return None
    values = [float(v) for v in sequence if v is not None]
    rv = math.sqrt(sum(math.log(b / a) ** 2 for a, b in zip(values[:-1], values[1:], strict=True)))
    return rv, math.log(values[-1] / values[240])


def _measure_one(
    event: dict[str, Any],
    centers: list[datetime],
    root: Path,
    as_of: datetime,
) -> tuple[dict[str, Any] | None, str | None]:
    center = timestamp(event["scheduled_at"])
    if center + timedelta(hours=4) > as_of:
        return None, "future_or_incomplete_release"
    observed = window(root, center)
    if observed is None:
        return None, "missing_event_prices"
    controls, excluded = [], Counter()
    for weeks in (-4, -3, -2, -1, 1, 2, 3, 4):
        candidate = center + timedelta(weeks=weeks)
        if candidate + timedelta(hours=4) > as_of:
            excluded["future_control"] += 1
        elif any(abs((other - candidate).total_seconds()) <= 8 * 3600 for other in centers):
            excluded["overlapping_catalog_event"] += 1
        else:
            baseline = window(root, candidate)
            if baseline is None or baseline[0] <= 0:
                excluded["missing_or_zero_control_prices"] += 1
            else:
                controls.append(baseline[0])
    if len(controls) < 3:
        return None, "insufficient_non_event_controls"
    return dict(
        event_key=event["event_key"],
        scheduled_at=center.isoformat(),
        event_rv=observed[0],
        btc_post4h_log_return=observed[1],
        control_mean_rv=sum(controls) / len(controls),
        controls=len(controls),
        excluded_controls=dict(excluded),
        ratio=observed[0] / (sum(controls) / len(controls)),
    ), None


def measure_events(
    events: list[dict[str, Any]],
    root: Path,
    as_of: datetime,
) -> dict[str, Any]:
    cutoff = timestamp(as_of)
    eligible = [e for e in events if timestamp(e["scheduled_at"]).year >= 2022]
    centers = [timestamp(e["scheduled_at"]) for e in eligible]
    result = {}
    for family in sorted({e["family"] for e in eligible}):
        rows, excluded = [], Counter()
        family_events = [e for e in eligible if e["family"] == family]
        for event in family_events:
            row, reason = _measure_one(event, centers, root, cutoff)
            if reason:
                excluded[reason] += 1
            elif row is not None:
                rows.append(row)
        ratio = sum(r["ratio"] for r in rows) / len(rows) if rows else None
        result[family] = dict(
            measured_vol_ratio=ratio,
            sample_count=len(rows),
            measured_grade=measured_grade(ratio, len(rows)),
            average_btc_impact=(
                sum(abs(r["btc_post4h_log_return"]) for r in rows) / len(rows) if rows else None
            ),
            coverage=dict(
                status="measured" if len(rows) >= 12 else "insufficient_sample",
                official_releases=len(family_events),
                used=len(rows),
                excluded=dict(excluded),
                known_catalog_only=True,
            ),
            event_measurements=rows,
        )
    return result
