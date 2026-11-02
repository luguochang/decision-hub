"""Two source current-window normalization, with no single-source fallback."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from statistics import fmean, pstdev

from ..ports.positioning_full import (
    FundingFeaturesV2,
    FundingObservationV1,
    Venue,
    VenueFundingV1,
    full_thresholds,
)

_PERIOD = 28800


def _bucket(at: datetime) -> datetime:
    return datetime.fromtimestamp(int(at.timestamp()) // _PERIOD * _PERIOD, UTC)


def _deduplicate(rows: Sequence[FundingObservationV1]) -> list[FundingObservationV1]:
    result: dict[tuple[str, str, str, datetime], FundingObservationV1] = {}
    if len({row.symbol for row in rows}) > 1:
        raise ValueError("positioning_funding_mixed_symbols")
    for row in rows:
        key = row.symbol, row.venue, row.kind, row.period_end
        old = result.get(key)
        if old is not None and (old.rate, old.cadence_seconds, old.settlement_at) != (
            row.rate,
            row.cadence_seconds,
            row.settlement_at,
        ):
            raise ValueError("positioning_funding_identity_conflict")
        if old is None or row.available_at < old.available_at:
            result[key] = row
    return sorted(result.values(), key=lambda row: row.period_end)


def _references(
    rows: Sequence[FundingObservationV1],
    t: datetime,
    days: float,
    jitter: float,
) -> tuple[list[FundingObservationV1], str | None]:
    low = t - timedelta(days=days)
    refs = [row for row in rows if row.kind == "reference" and low <= row.period_end < t]
    expected = int(days * 86400 / _PERIOD)
    if len(refs) < expected:
        return refs, "reference_90d_incomplete"
    if any(row.cadence_seconds != _PERIOD for row in refs):
        return refs, "reference_cadence_unknown"
    buckets = [_bucket(row.period_end) for row in refs]
    if any(
        (row.period_end - bucket).total_seconds() > jitter
        for row, bucket in zip(refs, buckets, strict=True)
    ):
        return refs, "reference_period_alignment_unknown"
    if any((b - a).total_seconds() != _PERIOD for a, b in zip(buckets, buckets[1:], strict=False)):
        return refs, "reference_period_gap"
    if (refs[0].period_end - low).total_seconds() > _PERIOD + jitter or (
        t - refs[-1].period_end
    ).total_seconds() > _PERIOD + jitter:
        return refs, "reference_coverage_incomplete"
    return refs, None


def _previous(
    rows: Sequence[FundingObservationV1],
    t: datetime,
    jitter: float,
) -> FundingObservationV1 | None:
    previous = next(
        (
            row
            for row in reversed(rows)
            if row.kind == "reference" and row.period_end <= t - timedelta(days=1)
        ),
        None,
    )
    if (
        previous is None
        or previous.cadence_seconds != _PERIOD
        or (t - timedelta(days=1) - previous.period_end).total_seconds() >= _PERIOD + jitter
    ):
        return None
    return previous


def _venue(
    rows: Sequence[FundingObservationV1],
    t: datetime,
    days: float,
    jitter: float,
) -> tuple[VenueFundingV1, list[FundingObservationV1], list[str]]:
    refs, error = _references(rows, t, days, jitter)
    errors = [error] if error else []
    current = next((row for row in reversed(rows) if row.kind == "current"), None)
    if (
        current is None
        or max((t - current.period_end).total_seconds(), (t - current.available_at).total_seconds())
        > 900
    ):
        errors.append("current_missing_or_stale")
        current = None
    if current is not None and (
        current.cadence_seconds != _PERIOD
        or current.settlement_at is None
        or not 0 <= (current.settlement_at - current.period_end).total_seconds() <= _PERIOD + jitter
    ):
        errors.append("current_period_unknown")
        current = None
    previous = _previous(rows, t, jitter)
    if previous is None:
        errors.append("previous_24h_missing_or_incompatible")
    rates = [float(row.rate) for row in refs]
    mean, std = (fmean(rates), pstdev(rates)) if rates else (None, None)
    if not error and (std is None or std <= 0):
        errors.append("reference_std_nonpositive")
    z = (
        (float(current.rate) - mean) / std
        if (not error and current is not None and mean is not None and std is not None and std > 0)
        else None
    )
    result = VenueFundingV1(
        reference_count=len(refs),
        mean=mean,
        std=std,
        z=z,
        current_rate=float(current.rate) if current else None,
        previous_rate=float(previous.rate) if previous else None,
        cadence_seconds=current.cadence_seconds if current else None,
        coverage_start=refs[0].period_end if refs else None,
        coverage_end=refs[-1].period_end if refs else None,
        current_settlement_at=current.settlement_at if current else None,
        previous_settlement_at=_bucket(previous.period_end) if previous else None,
    )
    return result, refs, errors


def _compatible(values: Sequence[VenueFundingV1], *, previous: bool = False) -> bool:
    periods = [
        row.previous_settlement_at if previous else row.current_settlement_at for row in values
    ]
    return periods[0] is not None and periods[0] == periods[1]


def _paired_percentile(
    a: VenueFundingV1,
    b: VenueFundingV1,
    left: Sequence[FundingObservationV1],
    right: Sequence[FundingObservationV1],
    value: float,
) -> tuple[float | None, int]:
    aa = {_bucket(row.period_end): float(row.rate) for row in left}
    bb = {_bucket(row.period_end): float(row.rate) for row in right}
    common = sorted(aa.keys() & bb.keys())
    if len(common) < 270 or any(
        (b - a).total_seconds() != _PERIOD for a, b in zip(common, common[1:], strict=False)
    ):
        return None, len(common)
    assert a.mean is not None and b.mean is not None and a.std and b.std
    pairs = [((aa[key] - a.mean) / a.std + (bb[key] - b.mean) / b.std) / 2 for key in common]
    rank = (sum(item < value for item in pairs) + sum(item <= value for item in pairs)) / (
        2 * len(pairs)
    )
    return rank, len(pairs)


def compute_funding(
    observations: Sequence[FundingObservationV1],
    *,
    as_of: datetime,
) -> FundingFeaturesV2:
    if as_of.utcoffset() is None:
        raise ValueError("positioning_funding_timezone_required")
    t, cfg = as_of.astimezone(UTC), full_thresholds()
    rows = [
        row for row in _deduplicate(observations) if row.period_end <= t and row.available_at <= t
    ]
    per_venue: dict[Venue, VenueFundingV1] = {}
    references: dict[Venue, list[FundingObservationV1]] = {}
    missing = []
    for venue in ("binance", "okx"):
        value, refs, errors = _venue(
            [row for row in rows if row.venue == venue],
            t,
            cfg["window_days"],
            cfg["source_jitter_seconds"],
        )
        per_venue[venue], references[venue] = value, refs
        missing.extend("funding_" + venue + ":" + error for error in errors)
    a, b = per_venue["binance"], per_venue["okx"]
    current_ok, previous_ok = _compatible([a, b]), _compatible([a, b], previous=True)
    if not current_ok:
        missing.append("funding_current_period_incompatible")
    if not previous_ok:
        missing.append("funding_previous_24h_period_incompatible")
    funding = (
        (a.current_rate + b.current_rate) / 2
        if (current_ok and a.current_rate is not None and b.current_rate is not None)
        else None
    )
    previous = (
        (a.previous_rate + b.previous_rate) / 2
        if (previous_ok and a.previous_rate is not None and b.previous_rate is not None)
        else None
    )
    f3 = (a.z + b.z) / 2 if current_ok and a.z is not None and b.z is not None else None
    percentile, count = (
        _paired_percentile(a, b, references["binance"], references["okx"], f3)
        if (f3 is not None)
        else (None, 0)
    )
    if f3 is not None and percentile is None:
        missing.append("funding_paired_reference_incomplete")
    return FundingFeaturesV2(
        as_of=t,
        f3=f3,
        f3_percentile=percentile,
        funding=funding,
        funding_previous_24h=previous,
        paired_reference_count=count,
        per_venue=per_venue,
        missing=tuple(missing),
    )
