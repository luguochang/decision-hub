"""Historical replay must preserve missing provenance and unqualified permissions."""

from __future__ import annotations

import hashlib
import importlib
import json
from datetime import UTC, datetime, timedelta

import pytest


def api(name):
    try:
        return importlib.import_module("research.positioning_model." + name)
    except ModuleNotFoundError:
        pytest.fail("T7 implementation absent: " + name)


def test_five_minute_ticks_are_exact_and_end_exclusive():
    r = api("replay")
    t = datetime(2025, 1, 1, tzinfo=UTC)
    assert list(r.ticks(t, t + timedelta(minutes=16))) == [
        t,
        t + timedelta(minutes=5),
        t + timedelta(minutes=10),
        t + timedelta(minutes=15),
    ]


def test_archive_rejects_tampered_original(tmp_path):
    a = api("replay_history")
    folder = tmp_path / "BTCUSDT"
    folder.mkdir()
    raw = b"period_end,close\n2025-01-01T01:00:00+00:00,100\n"
    (folder / "prices.csv").write_bytes(raw + b" ")
    (folder / "manifest.json").write_text(
        json.dumps(
            {
                "datasets": {
                    "klines_1h": {
                        "files": {
                            "2025-01-01": {
                                "filename": "prices.csv",
                                "sha256": hashlib.sha256(raw).hexdigest(),
                                "row_count": 1,
                            }
                        }
                    }
                }
            }
        )
    )
    archive = a.Archive(tmp_path)
    with pytest.raises(ValueError, match="sha256"):
        list(archive.records("BTCUSDT", "klines_1h", "2025-01-01", "2025-01-02"))


def test_episodes_confirm_distinct_bars_exit_and_cooldown():
    p = api("replay_policy")
    from packages.kernel.decision_hub_kernel.ports.positioning_risk import (
        PositioningRiskConditionV1,
    )

    rule = PositioningRiskConditionV1(scope_id="positioning:BTCUSDT", rule_id="crowding.long.high")
    episode = p.Episode()
    t = datetime(2025, 1, 1, tzinfo=UTC)
    assert not episode.step(rule, "true", t, t)
    assert not episode.step(rule, "true", t + timedelta(minutes=5), t)
    assert episode.step(rule, "true", t + timedelta(minutes=5), t + timedelta(minutes=5))
    assert not episode.step(rule, "true", t + timedelta(minutes=10), t + timedelta(minutes=10))
    assert not episode.step(rule, "false", t + timedelta(minutes=15), t + timedelta(minutes=15))
    assert not episode.step(rule, "true", t + timedelta(minutes=20), t + timedelta(minutes=20))
    assert not episode.step(rule, "true", t + timedelta(minutes=25), t + timedelta(minutes=25))
    assert episode.step(rule, "true", t + timedelta(hours=3), t + timedelta(hours=3))


def test_missing_okx_and_permissions_cannot_create_market_warning():
    p = api("replay_policy")
    from packages.kernel.decision_hub_kernel.application.positioning_features import (
        PositioningFeaturesV1,
    )

    t = datetime(2025, 1, 1, tzinfo=UTC)
    features = PositioningFeaturesV1(t, {"f3": 3.0}, 0.99, 0.1, "A", {}, ())
    row = p.evaluate_tick("BTCUSDT", features, None, None)
    assert row["rules"]["data.stale"]["truth"] == "true"
    assert row["rules"]["crowding.long.high"]["truth"] == "unknown"
    assert row["model_status"] == "unavailable"
    assert row["validated_states"] == []
    assert row["source_times"] == {"binance": None, "okx": None}
    assert row["reference_probabilities"] is None


def test_probability_functions_cannot_observe_future_prices():
    p = api("replay_policy")
    t = datetime(2025, 1, 1, tzinfo=UTC)
    minutes = {t - timedelta(minutes=i): 100.0 + (i % 2) for i in range(1441)}
    hours = {t - timedelta(hours=i): 100.0 + (i % 5) for i in range(24 * 91)}
    original = p.probabilities(minutes, hours, t)
    minutes[t + timedelta(minutes=1)] = 1e12
    hours[t + timedelta(hours=1)] = 1e12
    assert p.probabilities(minutes, hours, t) == original
    assert original[0] is not None


def test_path_annotation_preserves_gap_and_is_after_decision():
    p = api("replay_policy")
    t = datetime(2025, 1, 1, tzinfo=UTC)
    bars = {
        t + timedelta(minutes=i): (100.0, 104.0 if i == 20 else 100.0, 99.0, 100.0)
        for i in range(241)
    }
    assert p.outcome(bars, t) == {"up": True, "down": False}
    del bars[t + timedelta(minutes=10)]
    assert p.outcome(bars, t) is None


def test_strict_quiet_requires_path_range_not_just_flat_close():
    w = api("replay_windows")
    t = datetime(2025, 1, 1, tzinfo=UTC)
    bars = {t + timedelta(hours=i): (100.0, 101.0, 99.0, 100.0) for i in range(24 * 15 + 1)}
    selection = w.quiet_windows({"BTCUSDT": bars, "ETHUSDT": bars}, t, t + timedelta(days=15))
    assert selection["strict_count"] == 0
    assert selection["close_only_count"] == 9
    assert selection["strict_selected"] == []
    assert len(selection["close_only_selected"]) == 2


def test_each_window_contains_both_assets_and_every_tick():
    r = api("replay")
    from packages.kernel.decision_hub_kernel.application.positioning_features import (
        PositioningFeaturesV1,
    )

    t = datetime(2025, 1, 1, tzinfo=UTC)
    times = list(r.ticks(t, t + timedelta(minutes=15)))
    features = [PositioningFeaturesV1(at, {"f3": 3.0}, 0.99, 0.1, "A", {}, ()) for at in times]
    result = r.replay_asset("BTCUSDT", features, {}, {}, {})
    assert len(result["ticks"]) == 3
    assert result["summary"]["actual_market_alert_count"] == 0
    assert result["summary"]["actual_data_alert_count"] == 1
    assert result["summary"]["first_market_alert"] is None
    assert len(result["candidate_events"]) == 1
    assert result["candidate_events"][0]["authorized"] is False


def test_feature_stream_cannot_ingest_future_funding():
    r = api("replay")
    from decimal import Decimal

    from packages.kernel.decision_hub_kernel.application.positioning_features import PositioningRow

    t = datetime(2025, 1, 1, tzinfo=UTC)
    rows = [
        PositioningRow(
            t - timedelta(hours=8 * i), "funding_rate", Decimal(i % 7) / Decimal(10000), 28800
        )
        for i in range(274, -1, -1)
    ]

    class History:
        def features(self, *_):
            return iter(rows)

    before = list(r.feature_stream(History(), "BTCUSDT", t, t + timedelta(minutes=10)))
    rows.append(PositioningRow(t + timedelta(hours=8), "funding_rate", Decimal(9999), 28800))
    after = list(r.feature_stream(History(), "BTCUSDT", t, t + timedelta(minutes=10)))
    assert after == before
    assert before[0].values["f3"] is not None


def test_squeeze_selection_declusters_same_event_and_uses_existing_t4_identity(tmp_path):
    import pickle
    from types import SimpleNamespace

    w = api("replay_windows")
    t = datetime(2025, 1, 1, tzinfo=UTC)
    rows = [
        SimpleNamespace(
            symbol="ETHUSDT", as_of=t + timedelta(days=day), state=state, return24=ret, short=0.95
        )
        for day, state, ret in [(0, "B", 0.12), (1, "B", 0.11), (9, "B", 0.10), (20, "A", 0.99)]
    ]
    raw = pickle.dumps({"rows": rows})
    (tmp_path / "development.pkl").write_bytes(raw)
    (tmp_path / "selection-lock.json").write_text(
        json.dumps({"development_pickle_sha256": hashlib.sha256(raw).hexdigest()})
    )
    selection = w.squeeze_windows(tmp_path)
    assert [r["return24"] for r in selection["selected"]] == [0.12, 0.10]
    (tmp_path / "development.pkl").write_bytes(raw + b" ")
    with pytest.raises(ValueError, match="sha256"):
        w.squeeze_windows(tmp_path)


def price_archive(tmp_path, dataset, times, step):
    a = api("replay_history")
    for symbol in ("BTCUSDT", "ETHUSDT"):
        folder = tmp_path / symbol
        folder.mkdir()
        groups = {}
        for at in times:
            groups.setdefault((at - step).date().isoformat(), []).append(at)
        files = {}
        for day, values in groups.items():
            raw = (
                "period_end,open,high,low,close\n"
                + "".join(at.isoformat() + ",100,100.5,99.5,100\n" for at in values)
            ).encode()
            (folder / (day + ".csv")).write_bytes(raw)
            files[day] = {
                "filename": day + ".csv",
                "sha256": hashlib.sha256(raw).hexdigest(),
                "row_count": len(values),
            }
        (folder / "manifest.json").write_text(json.dumps({"datasets": {dataset: {"files": files}}}))
    return a.Archive(tmp_path)


@pytest.mark.parametrize(
    "dataset,step", [("klines_1m", timedelta(minutes=1)), ("klines_1h", timedelta(hours=1))]
)
def test_prices_include_previous_file_endpoint_and_filter_actual_timestamps(
    tmp_path, dataset, step
):
    t = datetime(2024, 1, 1, tzinfo=UTC)
    archive = price_archive(tmp_path, dataset, [t - step, t, t + step, t + 2 * step], step)
    bars = archive.prices("BTCUSDT", dataset, t, t + step)
    assert set(bars) == {t, t + step}


def test_quiet_first_day_uses_previous_file_midnight_close(tmp_path):
    w = api("replay_windows")
    t = datetime(2024, 1, 1, tzinfo=UTC)
    times = [t + timedelta(hours=i) for i in range(24 * 15 + 1)]
    archive = price_archive(tmp_path, "klines_1h", times, timedelta(hours=1))
    bars = {
        sym: archive.prices(sym, "klines_1h", t, t + timedelta(days=15))
        for sym in ("BTCUSDT", "ETHUSDT")
    }
    selection = w.quiet_windows(bars, t, t + timedelta(days=15))
    assert selection["strict_count"] == 9
    assert selection["strict_selected"][0]["as_of"] == t.isoformat()


def test_quiet_missing_coverage_is_reported_as_unknown():
    w = api("replay_windows")
    t = datetime(2024, 1, 1, tzinfo=UTC)
    bars = {t + timedelta(hours=i): (100.0, 100.5, 99.5, 100.0) for i in range(24 * 15 + 1)}
    del bars[t + timedelta(hours=1)]
    selection = w.quiet_windows({"BTCUSDT": bars, "ETHUSDT": bars}, t, t + timedelta(days=15))
    assert selection.get("coverage_unknown_starts") == [t.isoformat()]
    assert selection.get("coverage_complete_count") == 8
