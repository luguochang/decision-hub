"""Attach current BTC observations separately from historical event estimates."""

import math
from datetime import datetime
from typing import Any

from .perpetual_positioning_full_source import verify_live_observation
from .positioning_event_cards import timestamp
from .positioning_runtime import PositioningRuntimeStore


def _number(value: Any, *, percentile: bool = False) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if isinstance(value, bool) or not math.isfinite(number):
        return None
    return number if (0 <= number <= 1 if percentile else number >= 0) else None


def _full_context(row: dict[str, Any], as_of: datetime) -> dict[str, Any]:
    result = dict(feature_semantics="positioning-live-full.v2", state="unknown",
                  crowding={"long": None, "short": None},
                  gaps=["event_current_full_unavailable"])
    try:
        full = row["live_observation"]
        verify_live_observation(full, cutoff=as_of, symbol="BTCUSDT")
        if timestamp(full["as_of"]) != timestamp(row["as_of"]):
            raise ValueError("event_current_full_cutoff_mismatch")
        result.update(state=full["state"], crowding=full["crowding"],
                      gaps=["event_current_full_missing:" + name for name in full["missing"]])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return result


def _context(store: PositioningRuntimeStore, as_of: datetime) -> dict[str, Any]:
    value: dict[str, Any] = dict(
        symbol="BTCUSDT",
        status="unavailable",
        as_of=None,
        dvol=None,
        crowding={"long": None, "short": None},
        source_url=None,
        gaps=["event_current_market_unavailable"],
    )
    try:
        record = store.record()
        if record is None or timestamp(record["as_of"]) > as_of:
            return value
        rows = [row for row in record["instruments"] if row["symbol"] == "BTCUSDT"]
        if len(rows) != 1:
            return value
        row = rows[0]
        at = timestamp(row["as_of"])
        if at > as_of:
            return value
        value["as_of"] = at.isoformat()
        if (as_of - at).total_seconds() > 900:
            return value | dict(status="stale", gaps=["event_current_market_stale"])
        value["crowding"] = {
            side: _number(row.get("crowding", {}).get(side), percentile=True)
            for side in ("long", "short")
        }
        full_gaps: list[str] = []
        if record["schema_version"] == "positioning-runtime.v2":
            value.update(_full_context(row, as_of))
            full_gaps = value["gaps"]
        for metric in row.get("metrics", []):
            if metric["metric"] != "dvol" or metric["status"] != "ok":
                continue
            fetched = timestamp(metric["fetched_at"])
            period = timestamp(metric["period_end"]) if metric["period_end"] else fetched
            if 0 <= (as_of - fetched).total_seconds() <= 900 and (
                0 <= (as_of - period).total_seconds() <= 4500
            ):
                value.update(dvol=_number(metric["value"]), source_url=metric["source_url"])
        if value["dvol"] is not None or any(v is not None for v in value["crowding"].values()):
            value.update(status="available", gaps=list(full_gaps))
            if value["dvol"] is None:
                value["gaps"].append("event_current_dvol_unavailable")
            if any(v is None for v in value["crowding"].values()):
                value["gaps"].append("event_current_crowding_incomplete")
        return value
    except (OSError, ValueError, KeyError, TypeError):
        return value | dict(
            status="unavailable",
            dvol=None,
            crowding={"long": None, "short": None},
            gaps=["event_current_market_invalid"],
        )


def attach_event_market_context(
    dashboard: dict[str, Any], store: PositioningRuntimeStore, *, as_of: datetime
) -> dict[str, Any]:
    current = _context(store, timestamp(as_of))
    return dashboard | dict(
        events=[row | dict(market_context=current) for row in dashboard["events"]]
    )
