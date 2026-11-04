"""Additional official calendars. Unknown decision times are never substituted."""

import calendar
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from .calendar import DATE, release


def timed(
    family: str, at: datetime, url: str, known: datetime, phase: str | None = None
) -> dict[str, Any]:
    instant = at.astimezone(UTC).isoformat()
    return dict(
        family=family,
        event_key=f"{family}:{instant}:{phase or 'release'}",
        scheduled_at=instant,
        known_at=known.isoformat(),
        source_url=url,
        phase=phase,
    )


def parse_ism(text: str, url: str, known: datetime) -> list[dict[str, Any]]:
    rows = []
    pattern = (
        r"("
        + "|".join(calendar.month_name[1:])
        + r")\s+(20\d{2})\s*\|\s*(\d{1,2})\s*\|\s*(\d{1,2})"
    )
    for match in re.finditer(pattern, text):
        month, year, manufacturing, services = match.groups()
        for family, day in [("ism_manufacturing", manufacturing), ("ism_services", services)]:
            rows.append(release(family, f"{month} {day}", "10:00 AM", int(year), url, known))
    return rows


def derive_quarterly_expiries(text: str, url: str, known: datetime) -> list[dict[str, Any]]:
    if not re.search(
        r"Quarterly options expire on the last Friday of each calendar quarter at 08:00 UTC", text
    ):
        return []
    rows = []
    for year in range(2022, known.year + 2):
        for month in (3, 6, 9, 12):
            day = datetime(year, month, calendar.monthrange(year, month)[1], 8, tzinfo=UTC)
            at = day - timedelta(days=(day.weekday() - 4) % 7)
            rows.append(
                timed("crypto_options_expiry", at, url, known, "rule_derived_expiry")
                | {
                    "derived_rule": "deribit-quarterly-last-friday-0800utc",
                    "gaps": ["rule_derived_schedule_not_individual_release_announcement"],
                }
            )
    return rows


def _ecb_date(
    day: str, url: str, known: datetime, phase: str, end: str | None = None,
    gaps: tuple[str, ...] = (),
) -> dict[str, Any]:
    span = f"{day}/{end}" if end else day
    return dict(
        family="ecb", event_key=f"ecb:{span}:{phase}:EA", phase=phase, jurisdiction="EA",
        scheduled_at=None, time_precision="date", scheduled_date=day, scheduled_end_date=end,
        source_timezone=None, window_start_at=None, window_end_at=None,
        known_at=known.isoformat(), source_url=url, measurement_eligible=False,
        gaps=["source_time_unknown", "phase_measurement_unavailable", *gaps],
    )


def parse_ecb(html: str, url: str, known: datetime) -> list[dict[str, Any]]:
    entries, rows = [], []
    for index, day in enumerate(BeautifulSoup(html, "html.parser").select("dt")):
        description = day.find_next_sibling()
        text = ""
        if description and description.name == "dd":
            text = description.get_text(" ", strip=True)
        if re.search(r"non[-\s]monetary", text, re.I) or "monetary policy" not in text.lower():
            continue
        point = datetime.strptime(day.get_text(strip=True), "%d/%m/%Y").date().isoformat()
        entries.append((index, point, text))
    pending = None
    for index, point, text in entries:
        second = re.search(r"\bDay\s+2\b", text, re.I)
        conference = re.search(r"\bfollowed by (?:a )?press conference\b", text, re.I)
        if pending is not None:
            prior_index, start = pending
            if second and index == prior_index + 1 and point >= start:
                rows.append(_ecb_date(start, url, known, "policy_meeting", point))
                if conference:
                    rows.append(_ecb_date(point, url, known, "press_conference"))
                pending = None
                continue
            rows.append(_ecb_date(start, url, known, "policy_meeting",
                                  gaps=("meeting_day2_missing",)))
            pending = None
        if re.search(r"\bDay\s+1\b", text, re.I):
            pending = index, point
            continue
        gap = "meeting_day1_missing" if second else "meeting_day_marker_unknown"
        rows.append(_ecb_date(point, url, known, "policy_meeting", gaps=(gap,)))
        if conference:
            rows.append(_ecb_date(point, url, known, "press_conference"))
    if pending is not None:
        rows.append(_ecb_date(pending[1], url, known, "policy_meeting",
                              gaps=("meeting_day2_missing",)))
    return rows


def parse_boj(text: str, url: str, known: datetime) -> list[dict[str, Any]]:
    plain = BeautifulSoup(text, "html.parser").get_text(" ", strip=True)
    section = plain.split("総裁定例記者会見（予定）")[-1]
    match = re.search(r"(20\d{2})年(\d{1,2})月(\d{1,2})日.{0,7}?(\d{1,2}):(\d{2})", section)
    if not match:
        return []
    at = datetime(*map(int, match.groups()), tzinfo=ZoneInfo("Asia/Tokyo"))
    return [
        timed("boj", at, url, known, "press_conference")
        | {"gaps": ["decision_release_time_unknown", "known_press_conference_only"]}
    ]


def parse_michigan(text: str, url: str, known: datetime) -> list[dict[str, Any]]:
    plain = BeautifulSoup(text, "html.parser").get_text(" ", strip=True)
    match = re.search(
        r"Next data release:\s*\w+,\s*" + DATE + r",\s*(20\d{2}).*?at\s*(\d{1,2})am ET", plain
    )
    if not match:
        return []
    month, day, year, hour = match.groups()
    return [release("michigan_sentiment", f"{month} {day}", f"{hour}:00 AM", int(year), url, known)]


def parse_michigan_planned(text: str, url: str, known: datetime) -> list[dict[str, Any]]:
    year = re.search(r"RELEASE DATES FOR (20\d{2})", text)
    if not year:
        return []
    rows = []
    for match in re.finditer(DATE + r"\s+\w+\s+(Prelim|Final)", text):
        rows.append(
            release(
                "michigan_sentiment", f"{match[1]} {match[2]}", "10:00 AM", int(year[1]), url, known
            )
            | {
                "measurement_eligible": False,
                "gaps": ["planned_calendar_not_verified_actual_release"],
                "release_stage": match[3],
            }
        )
    return rows


def parse_claims(text: str, url: str, known: datetime) -> list[dict[str, Any]]:
    match = re.search(r"8:30\s*A\.M\.\s*\(Eastern\)\s*\w+,\s*" + DATE + r",\s*(20\d{2})", text)
    if not match:
        return []
    return [
        release("initial_claims", f"{match[1]} {match[2]}", "8:30 AM", int(match[3]), url, known)
    ]


def parse_fed_speeches(html: str, url: str, known: datetime) -> list[dict[str, Any]]:
    month = re.search(r"(20\d{2})-([a-z]+)\.htm", url)
    if not month:
        return []
    rows = []
    soup = BeautifulSoup(html, "html.parser")
    for row in soup.select(".panel-body > .row, .cal-nojs__row"):
        clock = row.select_one(".col-xs-2, .cal-nojs__time")
        content = row.select_one(".col-xs-7, .cal-nojs__event")
        dates = row.select_one(".col-xs-3, .cal-nojs__date")
        if not clock or not content or not dates:
            continue
        title = content.get_text(" ", strip=True)
        family = (
            "fed_speech"
            if re.search(r"Speech|Discussion|Testimony", title)
            else "fomc_minutes"
            if "FOMC Minutes" in title
            else None
        )
        time = clock.get_text(strip=True).replace(".", "").upper()
        if family is None or not re.fullmatch(r"\d{1,2}:\d{2}\s*[AP]M", time):
            continue
        for day in re.findall(r"\d{1,2}", dates.get_text()):
            rows.append(
                release(family, f"{month[2].title()} {day}", time, int(month[1]), url, known)
            )
    return rows


def parse_public_consensus(text: str, url: str, known: datetime) -> dict[str, Any]:
    for line in text.splitlines():
        match = re.search(
            r"([A-Z][a-z]{2} \d{2}, 20\d{2})\s*\([^)]*\)\s*\|\s*"
            r"\d{2}:\d{2}\s*\|\s*\|\s*(\d+(?:\.\d+)?)\s*\|",
            line,
        )
        if match:
            day = datetime.strptime(match[1], "%b %d, %Y").date()
            if day >= known.date():
                return dict(
                    scheduled_date=day.isoformat(),
                    value=float(match[2]),
                    source_url=url,
                    known_at=known.isoformat(),
                )
    return {}
