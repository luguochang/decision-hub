"""Parse frozen official calendars; release times use America/New_York DST."""

import re
from calendar import month_abbr, month_name
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

EASTERN = ZoneInfo("America/New_York")
LABELS = {
    "Consumer Price Index": "cpi",
    "Employment Situation": "nfp",
    "Producer Price Index": "ppi",
    "Job Openings and Labor Turnover": "jolts",
}
DATE = (r"(January|February|March|April|May|June|July|August|September|"
        r"October|November|December)\s+(\d{1,2})")
TIME = r"(\d{1,2}:\d{2})\s*(AM|PM)"


def release(
    family: str,
    date: str,
    time: str,
    year: int,
    url: str,
    known_at: datetime,
    phase: str | None = None,
) -> dict[str, Any]:
    local = datetime.strptime(f"{year} {date} {time}", "%Y %B %d %I:%M %p").replace(tzinfo=EASTERN)
    utc = local.astimezone(UTC)
    return dict(
        family=family,
        event_key=f"{family}:{utc.isoformat()}:{phase or 'release'}",
        scheduled_at=utc.isoformat(),
        known_at=known_at.isoformat(),
        source_url=url,
        phase=phase,
    )


def _bls_line(text: str, year: int, url: str, known_at: datetime) -> dict[str, Any] | None:
    date, time = re.search(DATE, text), re.search(TIME, text)
    family = next((key for label, key in LABELS.items() if label in text), None)
    if (not date or not time or not family or "State Job Openings" in text
            or "Employment Situation of" in text):
        return None
    return release(family, " ".join(date.groups()), " ".join(time.groups()), year, url, known_at)


def parse_bls(html: str, year: int, url: str, known_at: datetime) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    lines = [row.get_text(" ", strip=True) for row in soup.select("tr")]
    if not lines:
        lines = html.splitlines()
    rows = [_bls_line(line, year, url, known_at) for line in lines]
    return [r for r in rows if r is not None]


def parse_bea(html: str, year: int, url: str, known_at: datetime) -> list[dict[str, Any]]:
    rows = []
    for row in BeautifulSoup(html, "html.parser").select("tr"):
        text = row.get_text(" ", strip=True)
        family = "pce" if "Personal Income and Outlays" in text else None
        if re.search(r"\b(Gross Domestic Product|GDP)\s*\(", text):
            family = "gdp"
        date, time = re.search(DATE, text), re.search(TIME, text)
        if family and date and time:
            rows.append(
                release(
                    family, " ".join(date.groups()), " ".join(time.groups()), year, url, known_at
                )
            )
    return rows


def parse_fed(html: str, url: str, known_at: datetime) -> list[dict[str, Any]]:
    rows = []
    for row in BeautifulSoup(html, "html.parser").select(".fomc-meeting"):
        heading = row.find_previous(["h4", "h3"])
        year_match = re.search(r"(20\d{2}) FOMC Meetings", heading.get_text() if heading else "")
        month, days = row.select_one(".fomc-meeting__month"), row.select_one(".fomc-meeting__date")
        if not year_match or not month or not days:
            continue
        year = int(year_match[1])
        if not 2022 <= year <= 2026 or "notation" in days.get_text().lower():
            continue
        name = month.get_text(strip=True).split("/")[-1]
        if name in month_abbr:
            name = month_name[list(month_abbr).index(name)]
        digits = re.findall(r"\d+", days.get_text())
        if not digits:
            continue
        date = f"{name} {digits[-1]}"
        for phase, time in [("announcement", "2:00 PM"), ("press_conference", "2:30 PM")]:
            rows.append(release("fomc", date, time, year, url, known_at, phase))
        minutes = row.select_one(".fomc-meeting__minutes")
        match = re.search(
            r"Released (" + DATE + r"), (20\d{2})",
            minutes.get_text(" ", strip=True) if minutes else "",
        )
        if match:
            rows.append(release("fomc_minutes", match[1], "2:00 PM", int(match[4]), url, known_at))
    return rows


def parse_extra(
    text: str,
    kind: str,
    url: str,
    known_at: datetime,
) -> list[dict[str, Any]]:
    rows = []
    if kind == "treasury":
        plain = BeautifulSoup(text, "html.parser").get_text(" ", strip=True)
        pattern = (
            r"DOCUMENTS RELEASED at " + TIME + r".*?"
            r"next release is scheduled for " + DATE + r"\s*,?\s*(20\d{2})"
        )
        for match in re.finditer(pattern, plain, re.IGNORECASE):
            time, meridiem, month, day, year = match.groups()
            phase = "borrowing_estimate" if time == "3:00" else "refunding"
            if time in ("3:00", "8:30"):
                rows.append(
                    release(
                        "treasury_refunding",
                        f"{month} {day}",
                        f"{time} {meridiem}",
                        int(year),
                        url,
                        known_at,
                        phase,
                    )
                )
    elif kind == "retail":
        section = text.split("Advance Monthly Retail Trade Report")[-1].split(
            "## Monthly Retail Trade Report"
        )[0]
        for match in re.finditer(r"\|\s*" + DATE + r",\s*(20\d{2})", section):
            rows.append(
                release(
                    "retail_sales",
                    f"{match[1]} {match[2]}",
                    "8:30 AM",
                    int(match[3]),
                    url,
                    known_at,
                )
            )
    elif kind == "nvidia":
        match = re.search(r"conference call on \w+, " + DATE + r", at 2 p.m.", text)
        year = re.search(r"Oct\. 28, (20\d{2})", text)
        if match and year and "(5 p.m. ET)" in text:
            rows.append(
                release(
                    "mega_earnings",
                    f"{match[1]} {match[2]}",
                    "5:00 PM",
                    int(year[1]),
                    url,
                    known_at,
                    "earnings_call",
                )
            )
    return rows
