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


def parse_ecb(html: str, url: str, known: datetime) -> list[dict[str, Any]]:
    rows = []
    soup = BeautifulSoup(html, "html.parser")
    for day in soup.select("dt"):
        description = day.find_next_sibling("dd")
        text = description.get_text(" ", strip=True) if description else ""
        if "non-monetary" in text or "monetary policy" not in text or "Day 2" not in text:
            continue
        at = datetime.strptime(day.get_text(strip=True), "%d/%m/%Y").replace(
            hour=14, minute=15, tzinfo=ZoneInfo("Europe/Berlin")
        )
        rows.append(timed("ecb", at, url, known))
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
