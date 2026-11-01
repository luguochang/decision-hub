"""Offline, SHA-checked originals; prices become floats only at this boundary."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from bisect import bisect_left, bisect_right, insort
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

HOLDOUT = datetime(2026, 10, 1, tzinfo=UTC)
END = datetime(2026, 11, 1, tzinfo=UTC)
POLICY = "perp-close-target-method.v1"
TAILS = ("up_3pct", "down_3pct", "up_5pct", "down_5pct")


@dataclass(frozen=True)
class Sample:
    symbol: str
    as_of: datetime
    label_end: datetime
    published_at: datetime
    features: dict[str, float | str | None]
    label: int
    return4: float
    tail4: tuple[int, ...]
    base: tuple[float, ...] = (1 / 3,) * 3
    base_tail: tuple[float, ...] = (0.5,) * 4
    threshold: float = 0.005
    return24: float | None = None
    tail24: tuple[int, ...] | None = None
    state: str = "unknown"
    long: float | None = None
    short: float | None = None
    funding_cost: float | None = 0.0


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def records(root: Path, entry: dict[str, Any], audit: dict[str, Any]):
    path = root / entry["filename"]
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != entry["sha256"]:
        raise ValueError(f"raw_sha256_mismatch:{path}")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    if len(rows) != entry["row_count"]:
        raise ValueError(f"raw_row_count_mismatch:{path}")
    audit[str(path)] = {
        "sha256": digest,
        "rows": len(rows),
        "coverage_status": entry.get("coverage_status"),
    }
    return rows


def label_at(bars: dict[datetime, tuple[float, ...]], t: datetime, hours: int, theta: float):
    if t not in bars:
        return None
    path = [bars.get(t + timedelta(hours=i)) for i in range(1, hours + 1)]
    if any(row is None for row in path):
        return None
    path = [row for row in path if row is not None]
    first = bars[t][3]
    ret = path[-1][3] / first - 1
    high = max(row[1] for row in path) / first - 1
    low = min(row[2] for row in path) / first - 1
    return (
        0 if ret > theta else 2 if ret < -theta else 1,
        ret,
        (int(high >= 0.03), int(low <= -0.03), int(high >= 0.05), int(low <= -0.05)),
    )


def minute_thresholds(
    root: Path, entries: dict[str, Any], start: datetime, end: datetime, audit: dict[str, Any]
) -> dict[datetime, float]:
    """Original target formula, 1441 consecutive closes; gaps reset the window."""
    result, window = {}, deque()
    previous = None
    for day, entry in sorted(entries.items()):
        if not (start - timedelta(days=1)).strftime("%Y-%m-%d") <= day < end.strftime("%Y-%m-%d"):
            continue
        for row in records(root, entry, audit):
            t, price = datetime.fromisoformat(row["period_end"]), float(row["close"])
            if previous is not None and t - previous != timedelta(minutes=1):
                window.clear()
            window.append(price)
            if len(window) > 1441:
                window.popleft()
            if t >= start and t < end and t.hour % 4 == 0 and t.minute == 0 and len(window) == 1441:
                prices = list(window)
                variance = math.fsum(
                    math.log(b / a) ** 2 for a, b in zip(prices, prices[1:], strict=False)
                )
                theta = 0.25 * math.sqrt(variance) * math.sqrt(14400 / 86400)
                if theta > 0:
                    result[t] = theta
            previous = t
    return result


def _originals(root: Path, manifest: dict[str, Any], end: datetime, audit: dict[str, Any]):
    bars, funding, covered = {}, [], set()
    for dataset in ("klines_1h", "funding"):
        for day, entry in sorted(manifest["datasets"][dataset]["files"].items()):
            if day >= end.strftime("%Y-%m-%d"):
                continue
            if dataset == "funding" and entry.get("coverage_status") == "complete":
                covered.add(day)
            for row in records(root, entry, audit):
                t = datetime.fromisoformat(row["period_end"])
                if dataset == "funding":
                    funding.append((t, float(row["last_funding_rate"])))
                else:
                    bars[t] = tuple(float(row[key]) for key in ("open", "high", "low", "close"))
    return bars, funding, covered


def funding_cost(t: datetime, events: list[Any], covered: set[str]) -> float | None:
    end = t + timedelta(hours=4)
    if not {t.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")} <= covered:
        return None
    return sum(rate for stamp, rate in events if t < stamp <= end)


def _base(rows: list[Sample], bars: dict[datetime, tuple[float, ...]]) -> list[Sample]:
    from dataclasses import replace

    history = [(t, label_at(bars, t, 4, 0.005)) for t in sorted(bars) if t.hour % 4 == 0]
    history = [(t, value) for t, value in history if value is not None]
    queue, ranked, totals, result, pointer = deque(), [], [0] * 4, [], 0
    for row in rows:
        while pointer < len(history) and history[pointer][0] + timedelta(hours=4) <= row.as_of:
            stamp, value = history[pointer]
            queue.append((stamp, value))
            insort(ranked, value[1])
            totals = [a + b for a, b in zip(totals, value[2], strict=True)]
            pointer += 1
        while queue and queue[0][0] < row.as_of - timedelta(days=90):
            _, old = queue.popleft()
            ranked.pop(bisect_left(ranked, old[1]))
            totals = [a - b for a, b in zip(totals, old[2], strict=True)]
        n, theta = len(ranked), row.threshold
        down, upper = bisect_left(ranked, -theta), bisect_right(ranked, theta)
        base = ((n - upper + 1) / (n + 3), (upper - down + 1) / (n + 3), (down + 1) / (n + 3))
        result.append(replace(row, base=base, base_tail=tuple((v + 1) / (n + 2) for v in totals)))
    return result


def build(features: Path, expected_sha: str, data: Path, *, holdout: bool = False):
    if sha(features) != expected_sha:
        raise ValueError("features_sha256_mismatch")
    start = HOLDOUT if holdout else datetime(2022, 1, 1, tzinfo=UTC)
    end = END if holdout else HOLDOUT
    audit: dict[str, Any] = {"features_sha256": expected_sha, "raw": {}, "gaps": {}}
    with features.open(encoding="utf-8") as stream:
        source = list(csv.DictReader(stream))
    all_rows: list[Sample] = []
    for symbol in ("BTCUSDT", "ETHUSDT"):
        root = data / symbol
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        audit["raw"][str(root / "manifest.json")] = {"sha256": sha(root / "manifest.json")}
        bars, funding, covered = _originals(root, manifest, end, audit["raw"])
        thresholds = minute_thresholds(
            root, manifest["datasets"]["klines_1m"]["files"], start, end, audit["raw"]
        )
        rows, gaps = [], {"missing_target": 0, "missing_4h_path": 0, "missing_24h_path": 0}
        for record in source:
            if record["asset"] != symbol:
                continue
            t = datetime.fromisoformat(record["as_of"])
            if not start <= t < end:
                continue
            row = _sample(record, t, thresholds, bars, funding, covered, gaps)
            if row is not None:
                rows.append(row)
        all_rows.extend(_base(rows, bars))
        audit["gaps"][symbol] = gaps
    return sorted(all_rows, key=lambda r: (r.as_of, r.symbol)), audit


def _sample(
    record: dict[str, Any],
    t: datetime,
    thresholds: dict[datetime, float],
    bars: dict[datetime, tuple[float, ...]],
    funding: list[Any],
    covered: set[str],
    gaps: dict[str, Any],
) -> Sample | None:
    theta = thresholds.get(t)
    if theta is None:
        gaps["missing_target"] += 1
        return None
    four, day = label_at(bars, t, 4, theta), label_at(bars, t, 24, theta)
    if four is None:
        gaps["missing_4h_path"] += 1
        return None
    if day is None:
        gaps["missing_24h_path"] += 1

    def numeric(key: str) -> float | None:
        return float(record[key]) if record[key] else None

    vals: dict[str, float | str | None] = {key: numeric(key) for key in ("f3", "f4")}
    vals["f2"] = record["f2"] or None
    return Sample(
        record["asset"],
        t,
        t + timedelta(hours=4),
        t,
        vals,
        *four,
        threshold=theta,
        return24=day[1] if day else None,
        tail24=day[2] if day else None,
        state=record["state"],
        long=numeric("long_crowding"),
        short=numeric("short_crowding"),
        funding_cost=funding_cost(t, funding, covered),
    )
