"""按官方页面结构抽取物理发布行；不从当前日期推断缺失年份或时间。"""

import hashlib
import re
from datetime import date, datetime, time
from typing import Literal

from packages.core_v3.feature_store.calendar_bls import yearly_rows
from packages.core_v3.feature_store.calendar_html import Document, Node
from packages.core_v3.feature_store.calendar_models import (
    CalendarSourceSpec,
    EventSchedule,
    ParsedCalendarEvent,
)
from packages.core_v3.feature_store.calendar_sources import local_to_utc, pinned_zone, unavailable
from packages.core_v3.feature_store.consensus_models import digest

_MONTHS = {
    name: index
    for index, name in enumerate(
        (
            "",
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        )
    )
    if name
}


def _clock(text: str) -> time:
    match = re.fullmatch(r"(\d{1,2}):(\d{2})\s*([ap])\.?m\.?", text, re.I)
    if match is None or not 1 <= int(match[1]) <= 12:
        raise ValueError("日历缺少明确当地时钟。")
    return time(int(match[1]) % 12 + (12 if match[3].lower() == "p" else 0), int(match[2]))


def _child(node: Node, class_name: str) -> Node | None:
    return next((child for child in node.children if class_name in child.classes), None)


def _title_state(title: str) -> tuple[str, Literal["scheduled", "cancelled", "postponed"]]:
    if title.endswith(" (Cancelled)"):
        return title.removesuffix(" (Cancelled)"), "cancelled"
    if title.endswith(" (Postponed)"):
        return title.removesuffix(" (Postponed)"), "postponed"
    return title, "scheduled"


def _fed_rows(
    document: Document, source: CalendarSourceSpec
) -> list[tuple[Node, str, str, date, str]]:
    headings = [n.text() for n in document.root.walk() if n.tag in {"h2", "h3", "h4"}]
    month_name = next(name for name, number in _MONTHS.items() if number == source.month)
    if headings.count(f"{month_name} {source.year}") != 1:
        raise ValueError("美联储日历缺少明确年月。")
    result: list[tuple[Node, str, str, date, str]] = []
    for row in document.root.walk():
        clock, description, day = (_child(row, c) for c in ("col-xs-2", "col-xs-7", "col-xs-3"))
        if clock is None or description is None or day is None or not description.children:
            continue
        title = description.children[0].text()
        if _title_state(title)[0] not in {binding.title for binding in source.bindings}:
            continue
        reference = " ".join(child.text() for child in description.children[1:])
        if not day.text().isdigit():
            raise ValueError("美联储发布日不明确。")
        local_date = date(source.year, int(source.month or 0), int(day.text()))
        result.append((row, title, reference, local_date, clock.text()))
    return result


def _bea_rows(
    document: Document, source: CalendarSourceSpec
) -> list[tuple[Node, str, str, date, str]]:
    years = [
        n.text() for n in document.root.walk() if n.tag == "th" and n.text().startswith("Year ")
    ]
    if years != [f"Year {source.year}"]:
        raise ValueError("BEA 日历缺少明确年份。")
    result: list[tuple[Node, str, str, date, str]] = []
    for row in document.root.walk():
        if row.tag != "tr" or "scheduled-releases-type-press" not in row.classes:
            continue
        dates = [n.text() for n in row.walk() if "release-date" in n.classes]
        titles = [n.text() for n in row.walk() if "release-title" in n.classes]
        clocks = [n.text() for n in row.walk() if n.tag == "small"]
        if len(dates) != 1 or len(titles) != 1 or len(clocks) != 1:
            raise ValueError("BEA 发布行结构不完整。")
        month, day = dates[0].split()
        title, separator, reference = titles[0].partition(", ")
        if not separator:
            continue
        result.append(
            (row, title, reference, date(source.year, _MONTHS[month], int(day)), clocks[0])
        )
    return result


def parse_calendar(
    content: bytes, source: CalendarSourceSpec, tzif: bytes
) -> tuple[ParsedCalendarEvent, ...]:
    try:
        checked = CalendarSourceSpec.model_validate(
            source.model_dump(mode="python", warnings="error")
        )
        zone = pinned_zone(checked.timezone_policy, tzif)
        document = Document(content.decode("utf-8"))
        if checked.kind == "fed_monthly":
            rows = _fed_rows(document, checked)
        elif checked.kind == "bea_yearly":
            rows = _bea_rows(document, checked)
        elif checked.kind == "bls_yearly":
            rows = yearly_rows(document, checked)
        else:
            raise unavailable("source_schema_unverified")
        result: list[ParsedCalendarEvent] = []
        for binding in checked.bindings:
            matches = [
                (i, row)
                for i, row in enumerate(rows)
                if _title_state(row[1])[0] == binding.title and row[2] == binding.reference
            ]
            if len(matches) != 1:
                raise ValueError("发布身份缺失或歧义。")
            index, (node, title, _reference, local_date, clock) = matches[0]
            if not checked.coverage_start <= local_date <= checked.coverage_end:
                raise ValueError("发布日超出来源声明范围。")
            status = _title_state(title)[1]
            scheduled = (
                None
                if not clock and status != "scheduled"
                else local_to_utc(datetime.combine(local_date, _clock(clock)), zone)
            )
            state = EventSchedule(
                source_id=checked.source_id,
                agency=checked.agency,
                binding=binding,
                local_date=local_date,
                local_date_text=f"{local_date:%B} {local_date.day}",
                local_time_text=clock,
                scheduled_at=scheduled,
                precision="unknown" if scheduled is None else "exact",
                status=status,
                timezone_policy_sha256=digest(checked.timezone_policy.model_dump(mode="json")),
            )
            fragment = document.source[node.start : node.end].encode("utf-8")
            result.append(
                ParsedCalendarEvent(
                    schedule=state, row_index=index, row_sha256=hashlib.sha256(fragment).hexdigest()
                )
            )
        return tuple(result)
    except (ValueError, TypeError, KeyError, OverflowError, StopIteration):
        raise unavailable("calendar_structure_invalid") from None
