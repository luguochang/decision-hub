"""Calendar precision is separate from an observed release or election result."""

import re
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
            "scheduled_end_date",
            "timing_detail",
        )
    }
    result["time_precision"] = precision
    zone = result["source_timezone"]
    detail, last_day = result["timing_detail"], result["scheduled_end_date"]
    if precision != "date" and (detail is not None or last_day is not None):
        raise ValueError("event_date_detail_requires_date_precision")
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
        if last_day is not None and date.fromisoformat(last_day) < date.fromisoformat(
            result["scheduled_date"] or ""
        ):
            raise ValueError("event_date_range_order_invalid")
        if detail is not None:
            _validate_detail(detail, zone)
        if zone is None and (
            not isinstance(result["jurisdiction"], str) or not result["jurisdiction"].strip()
        ):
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


def _validate_detail(detail: Any, zone: str | None) -> None:
    if not isinstance(detail, dict):
        raise ValueError("event_timing_detail_invalid")
    if detail.get("kind") == "approximate_local_time":
        if (
            set(detail) != {"kind", "local_time"}
            or not zone
            or not isinstance(detail["local_time"], str)
            or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", detail["local_time"])
        ):
            raise ValueError("event_approximate_clock_invalid")
    elif detail.get("kind") == "after_stage":
        if set(detail) != {"kind", "event_key"} or not isinstance(detail["event_key"], str):
            raise ValueError("event_stage_reference_invalid")
    else:
        raise ValueError("event_timing_detail_invalid")


def validate_stage_relations(events: list[dict[str, Any]]) -> None:
    indexed = {row["event_key"]: row for row in events}
    for row in events:
        detail = row.get("timing_detail") or {}
        if row.get("phase") != "written_commentary" and detail.get("kind") != "after_stage":
            continue
        parent = indexed.get(detail.get("event_key"))
        identity = (
            "family",
            "jurisdiction",
            "scheduled_date",
            "scheduled_end_date",
            "source_timezone",
            "source_url",
            "source_sha256",
        )
        if (
            detail.get("kind") != "after_stage"
            or parent is None
            or parent is row
            or row.get("phase") != "written_commentary"
            or row.get("family") != "mega_earnings"
            or not row.get("jurisdiction")
            or parent.get("phase") != "earnings_release"
            or row.get("time_precision") != "date"
            or parent.get("time_precision") != "date"
            or not row.get("source_url", "").startswith("https://")
            or any(parent.get(key) != row.get(key) for key in identity)
            or timestamp(parent["known_at"]) > timestamp(row["known_at"])
        ):
            raise ValueError("event_commentary_release_identity_invalid")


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
    last = date.fromisoformat(row["scheduled_end_date"] or row["scheduled_date"])
    if row["source_timezone"] is not None:
        zone = ZoneInfo(row["source_timezone"])
        return (
            datetime.combine(day, time.min, zone).astimezone(UTC),
            datetime.combine(last + timedelta(days=1), time.min, zone).astimezone(UTC),
        )
    # Conservative visibility only; an unknown source timezone is not a release instant.
    lower = datetime.combine(day, time.min, UTC)
    upper = datetime.combine(last, time.min, UTC)
    return lower - timedelta(days=1), upper + timedelta(days=2)


def calendar_visible(event: dict[str, Any], as_of: datetime) -> bool:
    _start, end = timing_bounds(event)
    return end is None or end >= as_of - timedelta(days=7)


def calendar_sort_key(event: dict[str, Any]) -> tuple[datetime, str]:
    return timing_bounds(event)[0], event["event_key"]
