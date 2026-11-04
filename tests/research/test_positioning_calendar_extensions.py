"""Offline parsing contracts for the eight previously uncovered families."""

from datetime import UTC, datetime

from research.positioning_events.calendar_extensions import (
    derive_quarterly_expiries,
    parse_boj,
    parse_claims,
    parse_ecb,
    parse_fed_speeches,
    parse_ism,
    parse_michigan,
    parse_public_consensus,
)

NOW = datetime(2026, 11, 1, tzinfo=UTC)


def test_ism_uses_explicit_table_days_not_business_day_guess():
    text = "2026 ISM Reports\nNovember 2026 | 2 | 4\nDecember 2026 | 1 | 3"
    rows = parse_ism(text, "https://www.ismworld.org/calendar", NOW)
    assert len(rows) == 4
    assert rows[0]["scheduled_at"] == "2026-11-02T15:00:00+00:00"
    assert rows[1]["family"] == "ism_services"


def test_quarterly_expiries_are_explicitly_derived_from_verified_rule():
    text = "Quarterly options expire on the last Friday of each calendar quarter at 08:00 UTC."
    rows = derive_quarterly_expiries(text, "https://support.deribit.com/rule", NOW)
    assert (
        next(e for e in rows if e["scheduled_at"].startswith("2026-12"))["scheduled_at"]
        == "2026-12-25T08:00:00+00:00"
    )
    assert all(e["derived_rule"] == "deribit-quarterly-last-friday-0800utc" for e in rows)
    assert derive_quarterly_expiries("weekly Friday", "https://support.deribit.com/rule", NOW) == []


def test_ecb_only_monetary_day_two_without_inventing_clock_or_day_one():
    html = (
        "<dl><dt>17/12/2026</dt><dd>monetary policy meeting (Day 2)</dd>"
        "<dt>25/11/2026</dt><dd>non-monetary policy meeting</dd></dl>"
    )
    rows = parse_ecb(html, "https://www.ecb.europa.eu/calendar", NOW)
    assert len(rows) == 1 and rows[0]["scheduled_at"] is None
    assert rows[0]["scheduled_date"] == "2026-12-17"
    assert rows[0]["scheduled_end_date"] is None and rows[0]["source_timezone"] is None


def test_boj_press_conference_does_not_invent_decision_time():
    html = (
        "次回政策委員会 2026年12月17日、18日 総裁定例記者会見（予定） 2026年12月18日（金）15:30～"
    )
    rows = parse_boj(html, "https://www.boj.or.jp/about/calendar/", NOW)
    assert len(rows) == 1 and rows[0]["phase"] == "press_conference"
    assert rows[0]["scheduled_at"] == "2026-12-18T06:30:00+00:00"
    assert "decision_release_time_unknown" in rows[0]["gaps"]


def test_michigan_next_release_exact_eastern_time():
    text = "Next data release: Friday, November 6, 2026 for Preliminary November data at 10am ET"
    rows = parse_michigan(text, "https://www.sca.isr.umich.edu/", NOW)
    assert rows[0]["scheduled_at"] == "2026-11-06T15:00:00+00:00"


def test_claims_uses_embargo_date_not_week_ending_date():
    text = (
        "8:30 A.M. (Eastern) Thursday, October 29, 2026 "
        "UNEMPLOYMENT INSURANCE WEEKLY CLAIMS week ending October 24"
    )
    rows = parse_claims(text, "https://www.dol.gov/ui/data.pdf", NOW)
    assert len(rows) == 1 and rows[0]["scheduled_at"] == "2026-10-29T12:30:00+00:00"


def test_fed_speeches_use_only_timed_speech_rows():
    html = (
        '<h4>November 2026</h4><div class="cal-nojs__row">'
        '<div class="cal-nojs__time">12:15 p.m.</div>'
        '<div class="cal-nojs__event">Discussion - Vice Chair Bowman</div>'
        '<div class="cal-nojs__date">6</div></div>'
    )
    rows = parse_fed_speeches(
        html, "https://www.federalreserve.gov/newsevents/2026-november.htm", NOW
    )
    assert rows[0]["scheduled_at"] == "2026-11-06T17:15:00+00:00"


def test_public_consensus_is_matched_to_next_official_release_date():
    text = "Nov 02, 2026 (Oct) | 15:00 | | 54.7 | 54.5"
    value = parse_public_consensus(text, "https://www.investing.com/calendar", NOW)
    assert value["scheduled_date"] == "2026-11-02"
    assert value["value"] == 54.7
    assert value["known_at"] == NOW.isoformat()


def test_supplement_preserves_base_and_binds_public_consensus_without_direction(tmp_path):
    from packages.kernel.decision_hub_kernel.application.positioning_event_cards import (
        event_dashboard,
    )
    from packages.kernel.decision_hub_kernel.application.positioning_event_catalog import (
        load_catalog,
    )
    from research.positioning_events.supplement import build_material

    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "ism.web.txt").write_text(
        "ISM (https://www.ismworld.org/calendar)\nNovember 2026 | 2 | 4"
    )
    (raw / "consensus-ism.web.txt").write_text("Nov 02, 2026 (Oct) | 15:00 | | 54.7 | 54.5")
    base = {"schema_version": "positioning-event-material.v1", "events": [], "source_receipts": []}
    material = build_material(base, raw, tmp_path / "missing-prices", NOW)
    assert base["events"] == []
    cards = event_dashboard(load_catalog(), material, NOW)["events"]
    manufacturing = next(e for e in cards if e["family"] == "ism_manufacturing")
    assert manufacturing["consensus_value"] == 54.7
    assert manufacturing["consensus_status"] == "public_consensus"
    assert manufacturing["probabilities"] is None
    assert all(s["probabilities"] is None for s in manufacturing["scenarios"])
