"""有完整 Date/Time/Release 列与东部声明的年度文档形状；不猜月历格。"""

import re
from datetime import date

from packages.core_v3.feature_store.calendar_html import Document, Node
from packages.core_v3.feature_store.calendar_models import CalendarSourceSpec

_MONTHS = (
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
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _date(text: str, year: int) -> date:
    match = re.fullmatch(r"([A-Za-z]+), ([A-Za-z]+) (\d{1,2}), (\d{4})", text)
    if match is None or match[2] not in _MONTHS or int(match[4]) != year:
        raise ValueError("年度日历必须逐行完整注明星期、月、日、年。")
    result = date(year, _MONTHS.index(match[2]) + 1, int(match[3]))
    if match[1] != _WEEKDAYS[result.weekday()]:
        raise ValueError("年度日历星期与日期不符。")
    return result


def _cells(row: Node) -> list[str]:
    return [child.text() for child in row.children if child.tag in {"th", "td"}]


def yearly_rows(
    document: Document,
    source: CalendarSourceSpec,
) -> list[tuple[Node, str, str, date, str]]:
    text = document.root.text()
    if not re.search(r"All times (?:are |are in )Eastern Time\b", text):
        raise ValueError("年度日历缺少明确东部时钟声明。")
    result: list[tuple[Node, str, str, date, str]] = []
    for table in document.root.walk():
        if table.tag != "table":
            continue
        rows = [row for row in table.walk() if row.tag == "tr"]
        if not any(
            [cell.casefold() for cell in _cells(row)] == ["date", "time", "release"] for row in rows
        ):
            continue
        for row in rows:
            cells = _cells(row)
            if [cell.casefold() for cell in cells] == ["date", "time", "release"]:
                continue
            if len(cells) != 3:
                raise ValueError("年度日历必须保留明确三列。")
            release, separator, reference = cells[2].partition(" for ")
            if not separator or release not in {binding.title for binding in source.bindings}:
                continue
            result.append((row, release, reference, _date(cells[0], source.year), cells[1]))
    return result
