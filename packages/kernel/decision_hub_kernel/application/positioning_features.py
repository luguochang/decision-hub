"""Deterministic positioning features. Decimal input becomes float at this boundary."""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right, insort
from collections import deque
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from statistics import fmean, pstdev, stdev
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from packages.kernel.decision_hub_kernel.ports.positioning import PositioningSnapshotV1

_PATH = Path(__file__).resolve().parents[4] / "packs/positioning/thresholds.v1.yaml"
_CFG = {key.strip(): float(value.split("#")[0])
        for line in _PATH.read_text(encoding="utf-8").splitlines()
        if (parts := line.partition(":"))[1] and not line.lstrip().startswith("#")
        for key, value in [(parts[0], parts[2])]}
_DAYS = _CFG["window_days"] * 86400
_CADENCE = {"funding_rate": 28800, "dvol": 3600, "close": 3600}
_COLUMNS = {
    "metrics": {"oi_value": "sum_open_interest_value", "global_ls_ratio": "count_long_short_ratio",
                "top_ls_ratio": "sum_toptrader_long_short_ratio",
                "taker_ratio": "sum_taker_long_short_vol_ratio"},
    "funding": {"funding_rate": "last_funding_rate"},
    "klines_1h": {"close": "close"}, "dvol": {"dvol": "close"},
}


@dataclass(frozen=True)
class PositioningRow:
    period_end: datetime
    metric: str
    value: Decimal | None
    cadence_seconds: int = 300
    available_at: datetime | None = None
    reference: bool = True

    @property
    def visible_at(self) -> datetime:
        return max(self.period_end, self.available_at or self.period_end)

    def __post_init__(self) -> None:
        if self.period_end.utcoffset() is None or (
                self.available_at is not None and self.available_at.utcoffset() is None):
            raise ValueError("positioning_timezone_required")
        if self.cadence_seconds <= 0 or (self.value is not None and not self.value.is_finite()):
            raise ValueError("positioning_invalid_observation")
        object.__setattr__(self, "period_end", self.period_end.astimezone(UTC))
        if self.available_at is not None:
            object.__setattr__(self, "available_at", self.available_at.astimezone(UTC))


@dataclass(frozen=True)
class PositioningFeaturesV1:
    as_of: datetime
    values: dict[str, float | str | None]
    long_crowding: float | None
    short_crowding: float | None
    state: str
    sample_count: dict[str, int]
    missing: tuple[str, ...]
    schema_version: str = "positioning-features.v1"


def rows_from_history(record: Mapping[str, str], dataset: str) -> tuple[PositioningRow, ...]:
    end = datetime.fromisoformat(record["period_end"])
    return tuple(PositioningRow(end, metric, Decimal(text) if text else None,
                                _CADENCE.get(metric, 300))
                 for metric, column in _COLUMNS[dataset].items()
                 for text in [record.get(column, "")])


def row_from_snapshot(snapshot: PositioningSnapshotV1) -> PositioningRow | None:
    if snapshot.status != "ok" or snapshot.period_end is None:
        return None
    if (snapshot.venue != "binance" and not (
            snapshot.venue == "deribit" and snapshot.metric == "dvol")) or (
            snapshot.metric.startswith("liq_")):
        return None
    return PositioningRow(snapshot.period_end, snapshot.metric, snapshot.value,
                          _CADENCE.get(snapshot.metric, 300), snapshot.fetched_at,
                          snapshot.metric not in {"funding_rate", "dvol"})


@dataclass
class _Series:
    cadence: int
    times: list[datetime] = field(default_factory=list)
    values: list[float | None] = field(default_factory=list)
    exact: list[Decimal | None] = field(default_factory=list)
    nulls: list[int] = field(default_factory=lambda: [0])
    gaps: list[int] = field(default_factory=lambda: [0])
    ranked: list[float] = field(default_factory=list)
    window: deque[tuple[datetime, float | None]] = field(default_factory=deque)
    left: int = 0
    right: int = 0

    def add(self, t: datetime, value: float | None, exact: Decimal | None = None) -> None:
        if self.times and t <= self.times[-1]:
            raise ValueError("positioning_duplicate_or_unsorted_period")
        gap = bool(self.times and (t - self.times[-1]).total_seconds() > (
            self.cadence + _CFG["source_jitter_seconds"]))
        self.gaps.append(self.gaps[-1] + gap)
        self.nulls.append(self.nulls[-1] + (value is None))
        self.times.append(t)
        self.values.append(value)
        self.exact.append(exact if exact is not None else (
            Decimal(str(value)) if value is not None else None))

    def prepare(self, t: datetime) -> None:
        low = bisect_left(self.times, t - timedelta(seconds=_DAYS))
        high = bisect_left(self.times, t)
        for i in range(self.right, high):
            value = self.values[i]
            self.window.append((self.times[i], value))
            if value is not None:
                insort(self.ranked, value)
        while self.window and self.window[0][0] < t - timedelta(seconds=_DAYS):
            _, value = self.window.popleft()
            if value is not None:
                self.ranked.pop(bisect_left(self.ranked, value))
        self.left, self.right = low, high
        # Keep lookbacks plus the reference window; compact arrays only in large batches.
        cut = low - math.ceil(90000 / self.cadence)
        if cut > max(512, 691200 / self.cadence):
            self.times, self.values = self.times[cut:], self.values[cut:]
            self.exact = self.exact[cut:]
            self.nulls, self.gaps = self.nulls[cut:], self.gaps[cut:]
            self.left, self.right = low - cut, high - cut

    @property
    def mean(self) -> float:
        return fmean(self.ranked) if self.ranked else math.nan

    @property
    def std(self) -> float:
        return pstdev(self.ranked) if self.ranked else math.nan

    def percentile(self, value: float) -> float:
        return (bisect_left(self.ranked, value) + bisect_right(self.ranked, value)) / (
            2 * len(self.ranked))

    def at(self, t: datetime) -> float | None:
        i = bisect_right(self.times, t) - 1
        return self.values[i] if i >= 0 and (t - self.times[i]).total_seconds() < (
            self.cadence) else None

    def complete(self, t: datetime) -> bool:
        lo, hi = self.left, self.right
        return (hi - lo >= int(_DAYS / self.cadence) and hi > lo
                and self.times[lo] <= t - timedelta(seconds=_DAYS - self.cadence)
                and (t - self.times[hi - 1]).total_seconds() <= (
                    self.cadence + _CFG["source_jitter_seconds"])
                and self.nulls[hi] == self.nulls[lo]
                and self.gaps[hi] == self.gaps[lo + 1])

    def segment(self, t: datetime, seconds: int) -> list[float] | None:
        lo = bisect_right(self.times, t - timedelta(seconds=seconds)) - 1
        hi = bisect_right(self.times, t)
        if lo < 0 or self.at(t - timedelta(seconds=seconds)) is None or self.at(t) is None:
            return None
        if self.nulls[hi] != self.nulls[lo] or self.gaps[hi] != self.gaps[lo + 1]:
            return None
        return [value for value in self.values[lo:hi] if value is not None]

    def change(self, t: datetime, seconds: int) -> float | None:
        values = self.segment(t, seconds)
        if not values or values[0] <= 0:
            return None
        before = self.exact[bisect_right(self.times, t - timedelta(seconds=seconds)) - 1]
        current = self.exact[bisect_right(self.times, t) - 1]
        assert before is not None and current is not None
        return float((current - before) / before)


class _Engine:
    def __init__(self) -> None:
        self.series: dict[str, _Series] = {}
        self.current: dict[str, PositioningRow] = {}

    def add(self, row: PositioningRow) -> None:
        if not row.reference:
            self.current[row.metric] = row
            return
        series = self.series.setdefault(row.metric, _Series(row.cadence_seconds))
        if row.cadence_seconds != series.cadence:
            raise ValueError("positioning_cadence_changed")
        value = None if row.value is None else float(row.value)
        series.add(row.period_end, value, row.value)
        if row.metric == "oi_value":
            self.series.setdefault("oi_change_24h", _Series(series.cadence)).add(
                row.period_end, series.change(row.period_end, 86400))
        if row.metric == "close":
            prices = series.segment(row.period_end, 86400)
            rv = None
            if prices and len(prices) == 25 and all(price > 0 for price in prices):
                rv = stdev(math.log(b / a) for a, b in zip(
                    prices, prices[1:], strict=False)) * math.sqrt(
                    _CFG["annual_hours"])
            self.series.setdefault("rv", _Series(series.cadence)).add(row.period_end, rv)

    def compute(self, t: datetime) -> PositioningFeaturesV1:
        for series in self.series.values():
            series.prepare(t)
        values, counts = self._values(t)
        long, short = _crowding(values)
        state = _state(values, long, short)
        return PositioningFeaturesV1(t, values, long, short, state, counts,
                                     tuple(key for key, value in values.items() if value is None))

    def _one(self, t: datetime, metric: str, mode: str, seconds: int) -> tuple[float | None, int]:
        series = self.series.get(metric)
        count = len(series.ranked) if series else 0
        value = series.at(t) if series else None
        current = self.current.get(metric)
        if current is not None and (t - current.period_end).total_seconds() < (
                current.cadence_seconds):
            value = float(current.value) if current.value is not None else None
        if series is None or not series.complete(t) or value is None:
            return None, count
        if mode == "pct":
            value = series.percentile(value)
        elif mode == "z":
            std = series.std
            value = (value - series.mean) / std if std > 0 else None
        elif mode == "change":
            value = series.change(t, seconds)
        elif mode == "difference":
            previous = series.at(t - timedelta(seconds=seconds))
            value = value - previous if previous is not None else None
        elif mode == "demean":
            value -= series.mean
        return value, count

    def _values(self, t: datetime) -> tuple[dict[str, float | str | None], dict[str, int]]:
        values: dict[str, float | str | None] = {}
        counts: dict[str, int] = {}
        for name, metric, mode, seconds in [
            ("f1_4h", "oi_value", "change", 14400),
            ("f1_24h", "oi_value", "change", 86400),
            ("f3", "funding_rate", "z", 0), ("f4", "global_ls_ratio", "pct", 0),
            ("f5", "top_ls_ratio", "pct", 0), ("f8", "basis", "raw", 0),
            ("f8_deviation", "basis", "demean", 0), ("f9", "dvol", "pct", 0),
            ("f9_level", "dvol", "raw", 0), ("f9_change_24h", "dvol", "difference", 86400),
            ("f10", "rv", "raw", 0), ("rv_percentile", "rv", "pct", 0),
            ("oi_percentile", "oi_value", "pct", 0),
            ("f1_24h_percentile", "oi_change_24h", "pct", 0),
            ("f3_percentile", "funding_rate", "pct", 0),
            ("funding", "funding_rate", "raw", 0)]:
            values[name], counts[name] = self._one(t, metric, mode, seconds)
        funding = self.series.get("funding_rate")
        values["funding_previous_24h"] = funding.at(t - timedelta(days=1)) if funding else None
        counts["funding_previous_24h"] = int(values["funding_previous_24h"] is not None)
        price = self.series.get("close")
        change = price.change(t, 14400) if price and price.complete(t) else None
        oi = values["f1_4h"]
        values["f2"] = ("up" if change > 0 else "down" if change < 0 else "flat") + (
            "_oi_" + ("up" if oi > 0 else "down" if oi < 0 else "flat")) if (
            change is not None and isinstance(oi, float)) else None
        counts["f2"] = min(counts["f1_4h"], len(price.ranked) if price else 0)
        a, b = values["f4"], values["f5"]
        values["f6"] = a - b if isinstance(a, float) and isinstance(b, float) else None
        counts["f6"] = min(counts["f4"], counts["f5"])
        taker = self.series.get("taker_ratio")
        recent = taker.segment(t, 3600) if taker and taker.complete(t) else None
        recent = recent[1:] if recent else None
        values["f7"] = math.log(sum(recent) / len(recent)) if recent and sum(recent) > 0 else None
        counts["f7"] = len(recent) if recent else 0
        for name, series in self.series.items():
            if name.startswith("macro_"):
                values[name] = series.values[-1]
                counts[name] = int(series.values[-1] is not None)
        return values, counts


def _crowding(values: Mapping[str, float | str | None]) -> tuple[float | None, float | None]:
    f3, f4, oi = (values[key] for key in ("f3_percentile", "f4", "f1_24h_percentile"))
    if (not all(isinstance(value, float) for value in (f3, f4, oi))
            or values["f3"] is None or values["f2"] is None):
        return None, None
    assert isinstance(f3, float) and isinstance(f4, float) and isinstance(oi, float)
    bonus = _CFG["quadrant_bonus"]
    return (min(1.0, (f3 + f4 + oi) / 3 + bonus * (values["f2"] == "down_oi_up")),
            min(1.0, (2 - f3 - f4 + oi) / 3 + bonus * (values["f2"] == "up_oi_up")))


def _state(v: Mapping[str, float | str | None], long: float | None, short: float | None) -> str:
    funding, previous, oi = (v[key] for key in ("funding", "funding_previous_24h", "f1_24h"))
    c = (oi <= -_CFG["deleveraging_drop"] and funding < 0 <= previous) if (
        isinstance(oi, float) and isinstance(funding, float)
        and isinstance(previous, float)) else None
    a = long >= _CFG["crowding_high"] and funding > 0 if (
        long is not None and isinstance(funding, float)) else None
    b = short >= _CFG["crowding_high"] and funding < 0 if (
        short is not None and isinstance(funding, float)) else None
    dv, rv, level = (v[key] for key in ("f9", "rv_percentile", "oi_percentile"))
    d = dv < _CFG["compression_low"] and rv < _CFG["compression_low"] and (
        level > _CFG["compression_oi_high"]) if (
            isinstance(dv, float) and isinstance(rv, float) and isinstance(level, float)) else None
    for label, match in zip("CABD", (c, a, b, d), strict=True):
        if match:
            return label
    return "unknown" if None in (c, a, b, d) else "none"


def iter_features(rows: Iterable[PositioningRow], as_ofs: Iterable[datetime]
                  ) -> Iterator[PositioningFeaturesV1]:
    engine, iterator = _Engine(), iter(rows)
    row = next(iterator, None)
    previous: datetime | None = None
    for t in as_ofs:
        if t.utcoffset() is None or (previous is not None and t <= previous):
            raise ValueError("positioning_aware_increasing_as_of_required")
        t = t.astimezone(UTC)
        while row is not None and row.visible_at <= t:
            engine.add(row)
            row = next(iterator, None)
        previous = t
        yield engine.compute(t)


def compute_features(rows: Sequence[PositioningRow], *, as_of: datetime) -> PositioningFeaturesV1:
    visible = [row for row in rows if row.period_end <= as_of and row.visible_at <= as_of]
    assert all(row.period_end <= as_of and row.visible_at <= as_of for row in visible)
    return next(iter_features(sorted(visible, key=lambda row: row.visible_at), [as_of]))
