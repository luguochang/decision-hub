"""ECB date evidence, extracted from official raw SHA4a73c80b...fc514981."""

from datetime import UTC, datetime

from research.positioning_events.calendar_extensions import parse_ecb

AT = datetime(2026, 11, 5, tzinfo=UTC)
URL = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
# Exact dt/dd text from the frozen official HTML, not an inferred meeting rule.
NORMAL = """<dl><dt>25/11/2026</dt><dd>
Governing Council of the ECB: non-monetary policy meeting (in Frankfurt)<br/>
</dd><dt>16/12/2026</dt><dd>
Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 1)<br/>
</dd><dt>17/12/2026</dt><dd>
Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2),
followed by press conference<br/></dd></dl>"""
MISSING_LABEL = """<dl><dt>11/10/2028</dt><dd>
Governing Council of the ECB: monetary policy meeting in Frankfurt<br/>
</dd><dt>12/10/2028</dt><dd>
Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2),
followed by press conference<br/></dd></dl>"""


def test_official_pair_yields_meeting_range_and_separate_date_only_press_conference():
    rows = parse_ecb(NORMAL, URL, AT)
    assert len(rows) == 2
    meeting, conference = rows
    assert meeting["phase"] == "policy_meeting"
    assert meeting["scheduled_date"] == "2026-12-16"
    assert meeting["scheduled_end_date"] == "2026-12-17"
    assert meeting["event_key"] == "ecb:2026-12-16/2026-12-17:policy_meeting:EA"
    assert conference["phase"] == "press_conference"
    assert conference["scheduled_date"] == "2026-12-17"
    assert conference["scheduled_end_date"] is None
    for row in rows:
        assert row["scheduled_at"] is None and row["source_timezone"] is None
        assert row["time_precision"] == "date" and row["jurisdiction"] == "EA"
        assert row["window_start_at"] is None and row["window_end_at"] is None
        assert row["measurement_eligible"] is False
        assert "phase_measurement_unavailable" in row["gaps"]
        assert row["source_url"] == URL and row["known_at"] == AT.isoformat()


def test_actual_missing_day1_label_preserves_both_source_dates_without_inventing_range():
    rows = parse_ecb(MISSING_LABEL, URL, AT)
    meetings = [r for r in rows if r["phase"] == "policy_meeting"]
    assert len(rows) == 3 and len(meetings) == 2
    assert [r["scheduled_date"] for r in meetings] == ["2028-10-11", "2028-10-12"]
    assert all(r["scheduled_end_date"] is None for r in meetings)
    assert "meeting_day_marker_unknown" in meetings[0]["gaps"]
    assert "meeting_day1_missing" in meetings[1]["gaps"]
    assert rows[-1]["phase"] == "press_conference"
    assert rows[-1]["scheduled_date"] == "2028-10-12"


def test_isolated_day2_does_not_guess_day1_or_announce_a_press_conference():
    rows = parse_ecb("<dt>17/12/2026</dt><dd>monetary policy meeting (Day 2)</dd>", URL, AT)
    assert len(rows) == 1 and rows[0]["phase"] == "policy_meeting"
    assert rows[0]["scheduled_date"] == "2026-12-17"
    assert rows[0]["scheduled_end_date"] is None
    assert "meeting_day1_missing" in rows[0]["gaps"]


def test_real_source_dates_not_previous_day_arithmetic_define_the_range():
    rows = parse_ecb(NORMAL.replace("16/12/2026", "15/12/2026"), URL, AT)
    assert rows[0]["scheduled_date"] == "2026-12-15"
    assert rows[0]["scheduled_end_date"] == "2026-12-17"
    assert all(r["scheduled_at"] is None for r in rows)


def test_nonmonetary_entry_interrupts_pairing_and_never_becomes_a_policy_phase():
    html = NORMAL.replace("<dt>17/12/2026</dt>",
                          "<dt>16/12/2026</dt><dd>non-monetary policy meeting</dd>"
                          "<dt>17/12/2026</dt>")
    rows = parse_ecb(html, URL, AT)
    meetings = [r for r in rows if r["phase"] == "policy_meeting"]
    assert len(meetings) == 2
    assert all(r["scheduled_end_date"] is None for r in meetings)
    assert "meeting_day2_missing" in meetings[0]["gaps"]
    assert "meeting_day1_missing" in meetings[1]["gaps"]


def test_official_calendar_with_other_clock_text_does_not_supply_a_release_instant():
    rows = parse_ecb(NORMAL + "<footer>Updated 14:15 CET; archive 13:15</footer>", URL, AT)
    assert rows and all(r["scheduled_at"] is None and r["source_timezone"] is None for r in rows)


def test_date_without_its_own_description_does_not_borrow_the_next_dates_day2_phase():
    html = "<dl><dt>16/12/2026</dt><dt>17/12/2026</dt><dd>monetary policy meeting " \
        "(Day 2), followed by press conference</dd></dl>"
    rows = parse_ecb(html, URL, AT)
    assert len(rows) == 2
    assert {r["scheduled_date"] for r in rows} == {"2026-12-17"}


def test_build_material_ingests_date_and_exact_rows_without_sorting_none_against_string(tmp_path):
    from research.positioning_events.calendar_elections import parse_election_calendar
    from research.positioning_events.supplement import build_material

    base_event = parse_election_calendar("General Election Date 11/03/2026", URL, AT)[0]
    base = {"schema_version": "positioning-event-material.v1", "events": [base_event],
            "source_receipts": []}
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "ism.web.txt").write_text(
        "ISM (https://www.ismworld.org/calendar)\nNovember 2026 | 2 | 4", encoding="utf-8")
    result = build_material(base, raw, tmp_path / "no-prices", AT)
    assert len(result["events"]) == 3
    assert base["events"] == [base_event]
    assert {r["time_precision"] for r in result["events"] if "time_precision" in r} == {"date"}
    assert any(r["scheduled_at"] is None for r in result["events"])
    assert any(r["scheduled_at"] is not None for r in result["events"])
