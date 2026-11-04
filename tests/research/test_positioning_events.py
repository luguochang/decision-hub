"""Offline generic event cards; no old CPI schema is repurposed."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from packages.kernel.decision_hub_kernel.application.positioning_event_cards import (
    event_dashboard,
)
from packages.kernel.decision_hub_kernel.application.positioning_event_catalog import (
    CatalogEntry,
    load_catalog,
)
from research.positioning_events.measurement import measure_events, measured_grade

AT = datetime(2026, 11, 1, 12, tzinfo=UTC)
CATALOG = Path(__file__).parents[2] / "packs/events/catalog.v1.yaml"


def event(family, **overrides):
    return dict(
        event_key=family + ":fixture",
        family=family,
        scheduled_at=(AT + timedelta(hours=72)).isoformat(),
        known_at=AT.isoformat(),
        source_url="https://www.bls.gov/schedule/",
        **overrides,
    )


def test_catalog_all_families_and_no_wish_list_measured_grades():
    catalog = load_catalog(CATALOG)
    assert {
        "us_federal_election",
        "fomc",
        "cpi",
        "nfp",
        "pce",
        "ppi",
        "retail_sales",
        "gdp",
        "jolts",
        "ism_manufacturing",
        "ism_services",
        "treasury_refunding",
        "mega_earnings",
        "crypto_options_expiry",
        "initial_claims",
        "michigan_sentiment",
        "fed_speech",
        "fomc_minutes",
        "ecb",
        "boj",
    } == {c.family for c in catalog}
    assert all(c.measured_grade is None and c.measured_vol_ratio is None for c in catalog)
    with pytest.raises(ValidationError):
        CatalogEntry.model_validate(catalog[0].model_dump() | {"requested_grade": "X"})


@pytest.mark.parametrize("family", ["fomc", "cpi", "nfp", "pce"])
def test_four_requested_s_families_due_exactly_72h(family):
    out = event_dashboard(load_catalog(CATALOG), {"events": [event(family)]}, AT)
    card = out["events"][0]
    assert card["card_state"] == "volatility_only"
    assert card["title"] == next(c.title for c in load_catalog(CATALOG) if c.family == family)
    assert card["consensus_status"] == "expected_unknown"
    assert card["probabilities"] is None
    assert all(s["probabilities"] is None for s in card["scenarios"])
    assert card["grade"] is None


def test_timezone_boundary_future_knowledge_and_not_due():
    e = event("cpi") | {"scheduled_at": "2026-11-04T20:00:00+08:00"}
    catalog = load_catalog(CATALOG)
    assert (
        event_dashboard(catalog, {"events": [e]}, AT)["events"][0]["card_state"]
        == "volatility_only"
    )
    assert event_dashboard(catalog, {"events": [e]}, AT - timedelta(seconds=1))["events"] == []
    e["known_at"] = (AT - timedelta(days=1)).isoformat()
    assert (
        event_dashboard(catalog, {"events": [e]}, AT - timedelta(seconds=1))["events"][0][
            "card_state"
        ]
        == "not_due"
    )
    with pytest.raises(ValueError, match="timezone"):
        event_dashboard(catalog, {}, AT.replace(tzinfo=None))


def test_consensus_future_or_missing_history_never_manufactures_direction():
    e = event("nfp") | {
        "consensus": {
            "value": 100,
            "known_at": (AT + timedelta(seconds=1)).isoformat(),
            "source_url": "https://www.example.com/calendar",
        }
    }
    card = event_dashboard(load_catalog(CATALOG), {"events": [e]}, AT)["events"][0]
    assert card["consensus_status"] == "expected_unknown"
    e["consensus"]["known_at"] = AT.isoformat()
    card = event_dashboard(load_catalog(CATALOG), {"events": [e]}, AT)["events"][0]
    assert card["consensus_status"] == "public_consensus"
    assert card["consensus_source_url"] == e["consensus"]["source_url"]
    assert card["consensus_known_at"] == AT.isoformat()
    assert card["probabilities"] is None
    assert "insufficient_sample" in card["gaps"]


def test_measurement_missing_data_is_unknown_and_excluded(tmp_path):
    assert measured_grade(None, 0) is None
    assert measured_grade(4.0, 2) is None
    result = measure_events([event("cpi")], tmp_path, AT + timedelta(days=5))
    assert result["cpi"]["sample_count"] == 0
    assert result["cpi"]["measured_grade"] is None
    assert result["cpi"]["coverage"]["excluded"]["missing_event_prices"] == 1


def test_future_measurement_is_not_visible_in_historical_as_of():
    material = {
        "events": [event("cpi")],
        "measurements": {
            "cpi": {
                "known_at": (AT + timedelta(days=1)).isoformat(),
                "sample_count": 40,
                "measured_vol_ratio": 1.7,
                "measured_grade": "S",
            }
        },
    }
    out = event_dashboard(load_catalog(CATALOG), material, AT)
    assert out["events"][0]["grade"] is None
    assert next(c for c in out["catalog"] if c["family"] == "cpi")["sample_count"] == 0


def test_genuine_public_surprises_condition_direction_and_shrink_to_base():
    history = []
    for i in range(12):
        scheduled = AT - timedelta(days=i + 2)
        history.append(
            dict(
                event_key=f"nfp:{i}",
                family="nfp",
                actual_value=i % 3,
                expected_value=1,
                surprise_tolerance=0,
                threshold_policy_id="perp-close-target-method.v1",
                threshold_fraction=0.005,
                btc_4h_log_return=(-0.01 if i % 2 else 0.01),
                known_at=AT.isoformat(),
                scheduled_at=scheduled.isoformat(),
                source_url="https://www.bls.gov/news.release/empsit.htm",
                consensus_source_url="https://www.example.com/calendar",
                consensus_known_at=(scheduled - timedelta(hours=1)).isoformat(),
            )
        )
    e = event("nfp") | {
        "consensus": {
            "value": 1,
            "known_at": AT.isoformat(),
            "source_url": "https://www.example.com/calendar",
        }
    }
    out = event_dashboard(load_catalog(CATALOG), {"events": [e], "surprise_history": history}, AT)
    card = out["events"][0]
    assert card["card_state"] == "scenario_estimate"
    assert all(s["sample_count"] == 4 for s in card["scenarios"])
    assert all(abs(sum(s["probabilities"].values()) - 1) < 1e-9 for s in card["scenarios"])


def test_legacy_title_comes_from_family():
    from types import SimpleNamespace

    from packages.query_views.event_prevision import _event

    value = SimpleNamespace(
        event_key="fixture:pce",
        family="pce",
        status=None,
        reference_period="2026-10",
        scheduled_at=AT,
        forecast_id=None,
    )
    assert _event(value).title == "美国 PCE 与个人收支"


def threshold_history(**overrides):
    return (
        dict(
            event_key="nfp:target",
            family="nfp",
            actual_value=2,
            expected_value=1,
            surprise_tolerance=0,
            btc_4h_log_return=0.005,
            threshold_policy_id="perp-close-target-method.v1",
            threshold_fraction=0.01,
            known_at=AT.isoformat(),
            scheduled_at=(AT - timedelta(days=2)).isoformat(),
            source_url="https://www.bls.gov/news.release/empsit.htm",
            consensus_source_url="https://www.example.com/calendar",
            consensus_known_at=(AT - timedelta(days=3)).isoformat(),
        )
        | overrides
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"threshold_fraction": None},
        {"threshold_fraction": 0},
        {"threshold_fraction": -0.1},
        {"threshold_fraction": float("nan")},
        {"threshold_fraction": float("inf")},
        {"threshold_policy_id": None},
        {"threshold_policy_id": "fixed-0.1pct"},
    ],
)
def test_surprise_direction_requires_target_threshold_and_policy(overrides):
    from packages.kernel.decision_hub_kernel.application.positioning_event_cards import (
        _public_surprises,
    )

    assert _public_surprises([threshold_history(**overrides)], "nfp", AT) == []
    e = event("nfp") | {
        "consensus": {
            "value": 1,
            "known_at": AT.isoformat(),
            "source_url": "https://www.example.com/calendar",
        }
    }
    card = event_dashboard(
        load_catalog(CATALOG),
        {"events": [e], "surprise_history": [threshold_history(**overrides)]},
        AT,
    )["events"][0]
    assert "target_threshold_missing_or_invalid" in card["gaps"]
    assert card["probabilities"] is None


def test_surprise_outcomes_use_target_simple_return_not_default_log_threshold():
    import math

    from packages.kernel.decision_hub_kernel.application.positioning_event_cards import (
        _public_surprises,
    )

    result = _public_surprises([threshold_history()], "nfp", AT)
    assert result[0]["outcome"] == "neutral"
    result = _public_surprises(
        [threshold_history(btc_4h_log_return=math.log1p(0.01001))], "nfp", AT
    )
    assert result[0]["outcome"] == "up"
    result = _public_surprises(
        [threshold_history(btc_4h_log_return=math.log1p(-0.01001))], "nfp", AT
    )
    assert result[0]["outcome"] == "down"


def test_surprise_accepts_explicit_simple_return_and_target_decimal_string():
    from packages.kernel.decision_hub_kernel.application.positioning_event_cards import (
        _public_surprises,
    )

    sample = threshold_history(
        btc_4h_log_return=None, btc_4h_simple_return=0.01, threshold_fraction="0.01"
    )
    assert _public_surprises([sample], "nfp", AT)[0]["outcome"] == "neutral"


def test_complete_minute_window_realized_volatility_and_gap_rejection(tmp_path):
    import csv
    import math

    from research.positioning_events.measurement import _prices, window

    start = AT - timedelta(hours=4)
    path = tmp_path / f"{AT.date().isoformat()}.csv"
    rows = [
        {
            "period_end": (start + timedelta(minutes=i)).isoformat(),
            "close": 100 * math.exp(0.0001 * i),
        }
        for i in range(481)
    ]
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["period_end", "close"])
        writer.writeheader()
        writer.writerows(rows)
    rv, post4h = window(tmp_path, AT)
    assert rv == pytest.approx(math.sqrt(480) * 0.0001)
    assert post4h == pytest.approx(0.024)
    _prices.cache_clear()
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["period_end", "close"])
        writer.writeheader()
        writer.writerows(rows[:10] + rows[11:])
    assert window(tmp_path, AT) is None


def test_measurement_controls_exclude_other_catalog_windows(tmp_path, monkeypatch):
    from research.positioning_events import measurement

    target = AT - timedelta(days=60)
    monkeypatch.setattr(
        measurement, "window", lambda root, center: (2 if center == target else 1, 0)
    )
    events = [
        event("cpi") | {"scheduled_at": target.isoformat()},
        event("nfp") | {"scheduled_at": (target + timedelta(weeks=1)).isoformat()},
    ]
    result = measurement.measure_events(events, tmp_path, AT)
    row = result["cpi"]["event_measurements"][0]
    assert row["ratio"] == 2
    assert row["excluded_controls"]["overlapping_catalog_event"] == 1
    assert row["controls"] == 7
