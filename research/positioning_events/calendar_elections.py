"""Parse confirmed election schedules without manufacturing a results timestamp."""

import re
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

FAMILY = "us_federal_election"
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"


def _row(day: str, url: str, known: datetime, phase: str, jurisdiction: str) -> dict[str, Any]:
    return dict(
        family=FAMILY,
        event_key=f"{FAMILY}:{day}:{phase}:{jurisdiction}",
        phase=phase,
        jurisdiction=jurisdiction,
        known_at=known.isoformat(),
        source_url=url,
        scheduled_at=None,
        scheduled_date=None,
        source_timezone=None,
        window_start_at=None,
        window_end_at=None,
        measurement_eligible=False,
    )


def parse_election_calendar(text: str, url: str, known: datetime) -> list[dict[str, Any]]:
    plain = re.sub(r"\s+", " ", BeautifulSoup(text, "html.parser").get_text(" ", strip=True))
    match = re.search(r"General Election Date\s+(\d{1,2}/\d{1,2}/20\d{2})", plain, re.I)
    if not match:
        return []
    day = datetime.strptime(match[1], "%m/%d/%Y").date().isoformat()
    return [_row(day, url, known, "voting", "US") | dict(time_precision="date", scheduled_date=day)]


def parse_polling_schedule(
    text: str, url: str, known: datetime, *, jurisdiction: str, source_timezone: str
) -> list[dict[str, Any]]:
    plain = re.sub(r"\s+", " ", BeautifulSoup(text, "html.parser").get_text(" ", strip=True))
    general = re.search(r"20\d{2}\s+General Election\s*\(", plain, re.I)
    if general:
        plain = plain[general.start() :]
    day_pattern = r"(" + MONTHS + r")\s+(\d{1,2}),?\s+(20\d{2})"
    scheduled = re.search(r"\b(?:held|scheduled)\b.{0,160}?" + day_pattern, plain, re.I)
    day_match = re.search(day_pattern, scheduled[0]) if scheduled else re.search(day_pattern, plain)
    hours = re.search(
        r"polls.{0,120}?(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?)\s*"
        r"(?:to|[-–—])\s*(\d{1,2})(?::(\d{2}))?\s*(p\.?m\.?)",
        plain,
        re.I,
    )
    if not day_match or not hours:
        return []
    day = datetime.strptime(" ".join(day_match.groups()), "%B %d %Y").date()
    close_hour = int(hours[4]) % 12 + 12
    close = (
        datetime(
            day.year,
            day.month,
            day.day,
            close_hour,
            int(hours[5] or 0),
            tzinfo=ZoneInfo(source_timezone),
        )
        .astimezone(UTC)
        .isoformat()
    )
    shared = dict(source_timezone=source_timezone)
    return [
        _row(day.isoformat(), url, known, "poll_close", jurisdiction)
        | shared
        | dict(time_precision="exact", scheduled_at=close),
        _row(day.isoformat(), url, known, "count_reporting", jurisdiction)
        | shared
        | dict(
            time_precision="window",
            window_start_at=close,
            gaps=["results_progress_unverified", "certification_end_unknown"],
        ),
    ]
