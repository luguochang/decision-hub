"""Repeatable official schedule parsing on controlled offline HTML."""

from datetime import UTC, datetime

from research.positioning_events.calendar import parse_bea, parse_bls, parse_fed

NOW = datetime(2026, 11, 1, tzinfo=UTC)


def test_bls_official_table_no_inferred_release_dates():
    html = (
        "<table><tr><td>November 06</td><td>08:30 AM</td><td>Employment Situation</td></tr></table>"
    )
    rows = parse_bls(html, 2026, "https://www.bls.gov/schedule/2026/home.htm", NOW)
    assert len(rows) == 1
    assert rows[0]["family"] == "nfp"
    assert rows[0]["scheduled_at"] == "2026-11-06T13:30:00+00:00"


def test_bea_only_national_gdp_and_personal_income():
    html = ("<table><tr><td>November 25<br>8:30 AM</td><td>News</td>"
            "<td>Personal Income and Outlays, October 2026</td></tr>"
            "<tr><td>December 2<br>8:30 AM</td><td>News</td>"
            "<td>GDP by County</td></tr></table>")
    rows = parse_bea(html, 2026, "https://www.bea.gov/news/schedule", NOW)
    assert len(rows) == 1 and rows[0]["family"] == "pce"


def test_fed_announcement_and_press_conference_are_distinct():
    html = ('<h4>2026 FOMC Meetings</h4><div class="fomc-meeting">'
            '<div class="fomc-meeting__month">December</div>'
            '<div class="fomc-meeting__date">8-9*</div></div>')
    rows = parse_fed(html, "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", NOW)
    assert [r["scheduled_at"] for r in rows] == [
        "2026-12-09T19:00:00+00:00",
        "2026-12-09T19:30:00+00:00",
    ]
    assert {r["phase"] for r in rows} == {"announcement", "press_conference"}


def test_fed_cross_month_meeting_uses_final_month_and_day():
    html = (
        '<h4>2023 FOMC Meetings</h4><div class="fomc-meeting">'
        '<div class="fomc-meeting__month">Jan/Feb</div>'
        '<div class="fomc-meeting__date">31-1</div></div>'
    )
    rows = parse_fed(html, "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", NOW)
    assert rows[0]["scheduled_at"] == "2023-02-01T19:00:00+00:00"


def test_extra_calendars_parse_only_confirmed_official_times():
    from research.positioning_events.calendar import parse_extra

    treasury = (
        "DOCUMENTS RELEASED at 3:00 PM Monday, August 3, 2026 "
        "(The next release is scheduled for November 2, 2026) "
        "DOCUMENTS RELEASED at 8:30 AM Wednesday, August 5, 2026 "
        "(The next release is scheduled for November 4, 2026)"
    )
    rows = parse_extra(treasury, "treasury", "https://home.treasury.gov/test", NOW)
    assert [r["scheduled_at"] for r in rows] == [
        "2026-11-02T20:00:00+00:00",
        "2026-11-04T13:30:00+00:00",
    ]


def test_bls_annual_family_employment_report_is_not_nonfarm():
    text = 'Thursday, April 21, 2022 10:00 AM Employment Situation of Veterans for Annual 2021'
    assert parse_bls(text, 2022, 'https://www.bls.gov/schedule/2022/home.htm', NOW) == []
