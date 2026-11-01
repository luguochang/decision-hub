"""Pure calculations on observations with explicit configured availability."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class MacroObservation:
    observation_date: date
    available_at: datetime
    value: Decimal | None


def _visible(rows: Sequence[MacroObservation], as_of: datetime) -> list[MacroObservation]:
    if any(row.available_at.tzinfo is None for row in rows):
        raise ValueError("macro_observation_timezone_required")
    return sorted((row for row in rows if row.available_at <= as_of
                   and row.observation_date <= as_of.date()), key=lambda row: row.observation_date)


def _scaled(rows: Sequence[MacroObservation], divisor: Decimal) -> list[MacroObservation]:
    return [MacroObservation(row.observation_date, row.available_at,
                             None if row.value is None else row.value / divisor) for row in rows]


def _combine(
    anchor: Sequence[MacroObservation], others: Sequence[Sequence[MacroObservation]],
    multipliers: Sequence[Decimal],
) -> list[MacroObservation]:
    indexes = [{row.observation_date: row for row in rows} for rows in others]
    result: list[MacroObservation] = []
    for row in anchor:
        parts = [row, *(index.get(row.observation_date) for index in indexes)]
        value = None if any(part is None or part.value is None for part in parts) else sum(
            (part.value * factor for part, factor in zip(parts, multipliers, strict=True)
             if part is not None and part.value is not None), Decimal(0)
        )
        release = max(part.available_at for part in parts if part is not None)
        result.append(MacroObservation(row.observation_date, release, value))
    return result


def _text(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _metric(
    name: str, label: str, unit: str, rows: Sequence[MacroObservation],
) -> dict[str, Any]:
    latest = rows[-1] if rows else None
    value = latest.value if latest else None
    past = [row.value for row in rows if latest and row.observation_date < latest.observation_date
            and row.observation_date >= latest.observation_date - timedelta(days=365)
            and row.value is not None]
    percentile = (Decimal(sum(item <= value for item in past)) / len(past)
                  if value is not None and past else None)
    by_day = {row.observation_date: row.value for row in rows}
    changes: list[str | None] = []
    for days in (7, 28):
        prior = by_day.get(latest.observation_date - timedelta(days=days)) if latest else None
        changes.append(_text(value - prior) if value is not None and prior is not None else None)
    return dict(id=name, label=label, unit=unit, value=_text(value),
                observation_date=latest.observation_date.isoformat() if latest else None,
                available_at=latest.available_at.astimezone(UTC).isoformat() if latest else None,
                percentile_1y=_text(percentile.quantize(Decimal("0.000001")))
                if percentile is not None else None,
                weekly_change=changes[0], four_week_change=changes[1])


def macro_liquidity_dashboard(
    history: Mapping[str, Sequence[MacroObservation]], as_of: datetime,
) -> dict[str, Any]:
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("macro_query_timezone_required")
    as_of = as_of.astimezone(UTC)
    rows = {series: _visible(items, as_of) for series, items in history.items()}
    billions = {series: _scaled(rows.get(series, []), Decimal(1000))
                for series in ("WALCL", "WTREGEN", "WRESBAL")}
    net = _combine(billions["WALCL"], [billions["WTREGEN"], rows.get("RRPONTSYD", [])],
                   [Decimal(1), Decimal(-1), Decimal(-1)])
    reserves = [MacroObservation(row.observation_date, row.available_at,
                                None if row.value is None else row.value - Decimal(2800))
                for row in billions["WRESBAL"]]
    spread = _scaled(_combine(rows.get("SOFR", []), [rows.get("IORB", [])],
                              [Decimal(1), Decimal(-1)]), Decimal("0.01"))
    specs = [("net_liquidity", "净流动性", "十亿美元", net),
             ("tga", "TGA（周均）", "十亿美元", billions["WTREGEN"]),
             ("reverse_repo", "逆回购", "十亿美元", rows.get("RRPONTSYD", [])),
             ("reserve_distance", "准备金距2.8万亿下限", "十亿美元", reserves),
             ("sofr_iorb", "SOFR−IORB", "基点", spread),
             ("usd", "美元广义指数", "指数", rows.get("DTWEXBGS", [])),
             ("nominal_yield", "10年名义利率", "%", rows.get("DGS10", [])),
             ("real_yield", "10年实际利率", "%", rows.get("DFII10", [])),
             ("high_yield_spread", "高收益债利差", "%", rows.get("BAMLH0A0HYM2", [])),
             ("vix", "VIX", "指数", rows.get("VIXCLS", []))]
    return dict(schema_version="macro-liquidity.v1", as_of=as_of.isoformat(),
                timing_basis="configured_release_schedule",
                vintage_status="current_visible_not_historical_vintage",
                metrics=[_metric(*spec) for spec in specs])
