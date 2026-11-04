"""Calendar precision is separate from an observed release or election result."""

from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def timestamp(value: str | datetime) -> datetime:
    result = datetime.fromisoformat(value) if isinstance(value, str) else value
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("event_timezone_required")
    return result.astimezone(UTC)


def timing_fields(event: dict[str, Any]) -> dict[str, Any]:
    precision = event.get("time_precision", "exact")
    result = {
        key: event.get(key)
        for key in (
            "scheduled_at",
            "scheduled_date",
            "source_timezone",
            "jurisdiction",
            "window_start_at",
            "window_end_at",
        )
    }
    result["time_precision"] = precision
    zone = result["source_timezone"]
    if zone is not None:
        try:
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError, TypeError) as error:
            raise ValueError("event_source_timezone_invalid") from error
    if precision == "exact":
        if not result["scheduled_at"] or any(
            result[key] is not None
            for key in ("scheduled_date", "window_start_at", "window_end_at")
        ):
            raise ValueError("event_exact_timing_invalid")
        result["scheduled_at"] = timestamp(result["scheduled_at"]).isoformat()
    elif precision == "date":
        if result["scheduled_at"] is not None or any(
            result[key] is not None for key in ("window_start_at", "window_end_at")
        ):
            raise ValueError("event_date_timing_invalid")
        date.fromisoformat(result["scheduled_date"] or "")
        if zone is None and result["jurisdiction"] != "US":
            raise ValueError("event_date_source_timezone_required")
    elif precision == "window":
        if result["scheduled_at"] is not None or result["scheduled_date"] is not None:
            raise ValueError("event_window_timing_invalid")
        if not result["window_start_at"]:
            raise ValueError("event_window_start_required")
        start = timestamp(result["window_start_at"])
        end = timestamp(result["window_end_at"]) if result["window_end_at"] else None
        if end is not None and end <= start:
            raise ValueError("event_window_order_invalid")
        result.update(
            window_start_at=start.isoformat(), window_end_at=end.isoformat() if end else None
        )
    else:
        raise ValueError("event_time_precision_invalid")
    return result


def timing_bounds(event: dict[str, Any]) -> tuple[datetime, datetime | None]:
    row = timing_fields(event)
    if row["time_precision"] == "exact":
        point = timestamp(row["scheduled_at"])
        return point, point
    if row["time_precision"] == "window":
        return timestamp(row["window_start_at"]), (
            timestamp(row["window_end_at"]) if row["window_end_at"] else None
        )
    day = date.fromisoformat(row["scheduled_date"])
    if row["source_timezone"] is not None:
        zone = ZoneInfo(row["source_timezone"])
        return (
            datetime.combine(day, time.min, zone).astimezone(UTC),
            datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(UTC),
        )
    # Conservative visibility bounds only; no national instant is published or measured.
    lower = datetime.combine(day, time.min, UTC)
    return lower - timedelta(days=1), lower + timedelta(days=2)


def calendar_visible(event: dict[str, Any], as_of: datetime) -> bool:
    _start, end = timing_bounds(event)
    return end is None or end >= as_of - timedelta(days=7)


def calendar_sort_key(event: dict[str, Any]) -> tuple[datetime, str]:
    return timing_bounds(event)[0], event["event_key"]
