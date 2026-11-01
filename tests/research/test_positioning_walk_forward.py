"""Behavioral checks for chronological qualification and the frozen JSON boundary."""

from __future__ import annotations

import hashlib
import importlib
import json
import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest


def api(name: str):
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError:
        pytest.fail(f"T4 implementation is absent: {name}")


def samples(signal: bool):
    data = api("research.positioning_model.dataset")
    rng = random.Random(431 if signal else 991)
    rows = []
    start = datetime(2022, 1, 1, tzinfo=UTC)
    count = int((datetime(2026, 11, 1, tzinfo=UTC) - start).total_seconds() // 14400)
    for i in range(count):
        t = start + timedelta(hours=4 * i)
        for symbol in ("BTCUSDT", "ETHUSDT"):
            group = rng.randrange(5)
            probabilities = (
                ((0.2, 0.2, 0.6) if group == 4 else (0.7, 0.2, 0.1))
                if (signal)
                else (1 / 3, 1 / 3, 1 / 3)
            )
            u = rng.random()
            label = 0 if u < probabilities[0] else 1 if u < sum(probabilities[:2]) else 2
            rows.append(
                data.Sample(
                    symbol,
                    t,
                    t + timedelta(hours=4),
                    t,
                    {"f3": group + rng.random() * 0.01, "f4": rng.random(), "f2": "up_oi_up"},
                    label,
                    (0.01, 0, -0.01)[label],
                    (0, 0, 0, 0),
                    base=(0.6, 0.2, 0.2) if signal else (1 / 3,) * 3,
                )
            )
    return rows


@pytest.mark.parametrize("signal,expected", [(True, True), (False, False)])
def test_planted_signal_qualifies_and_random_does_not(signal, expected):
    wf = api("research.positioning_model.walk_forward")
    rows = samples(signal)
    development = [r for r in rows if r.as_of < datetime(2026, 10, 1, tzinfo=UTC)]
    holdout = [r for r in rows if r.as_of >= datetime(2026, 10, 1, tzinfo=UTC)]
    predictions, _ = wf.walk_forward(development)
    final = wf.predict_holdout(development, holdout)
    result = wf.qualify(predictions, final)
    assert result["qualified"] is expected, result
    assert result["bootstrap_repetitions"] == 1000
    assert all(p.sample.as_of.month != 10 or p.sample.as_of.year != 2026 for p in predictions)


def test_fit_excludes_label_end_after_cutoff_and_unpublished_features():
    models = api("research.positioning_model.models")
    data = api("research.positioning_model.dataset")
    cutoff = datetime(2024, 2, 1, tzinfo=UTC)
    row = data.Sample(
        "BTCUSDT",
        cutoff - timedelta(hours=4),
        cutoff,
        cutoff - timedelta(hours=4),
        {"f3": 1.0},
        2,
        -0.01,
        (0,) * 4,
    )
    rows = [row] * 35 + [replace(row, label_end=cutoff + timedelta(seconds=1))] * 80
    rows += [replace(row, published_at=cutoff + timedelta(seconds=1))] * 80
    model = models.fit(rows, cutoff, ("f3",), 50)
    assert sum(cell["n"] for cell in model["cells"].values()) == 35
    assert model["training_cutoff"] == cutoff.isoformat()


def test_cold_cell_missing_and_normalization():
    models = api("research.positioning_model.models")
    data = api("research.positioning_model.dataset")
    cutoff = datetime(2024, 2, 1, tzinfo=UTC)
    row = data.Sample(
        "BTCUSDT",
        cutoff - timedelta(hours=4),
        cutoff,
        cutoff - timedelta(hours=4),
        {"f3": 1.0},
        2,
        -0.01,
        (0,) * 4,
    )
    base = (0.1, 0.2, 0.7)
    model = models.fit([row] * 29, cutoff, ("f3",), 50)
    assert models.estimate(model, row.features, base)[2] == "insufficient_sample"
    assert models.estimate(model, {}, base)[0] == base
    model = models.fit([row] * 30, cutoff, ("f3",), 50)
    p, _, reason = models.estimate(model, row.features, base)
    assert reason == "ok"
    assert sum(p) == pytest.approx(1)
    assert p[2] > 0.7


def test_month_selection_cannot_observe_current_month_or_october():
    wf = api("research.positioning_model.walk_forward")
    rows = samples(False)
    cutoff = datetime(2024, 5, 1, tzinfo=UTC)
    a = wf.select(rows, cutoff)
    poison = [
        replace(r, label=2, features={"f3": 9999}) if r.label_end > cutoff else r for r in rows
    ]
    assert wf.select(poison, cutoff) == a
    with pytest.raises(ValueError, match="holdout"):
        wf.walk_forward(rows)


def frozen(tmp_path: Path, qualified: bool, tails=None):
    data = api("research.positioning_model.dataset")
    models = api("research.positioning_model.models")
    t = datetime(2026, 10, 1, tzinfo=UTC)
    row = data.Sample(
        "BTCUSDT",
        t - timedelta(hours=4),
        t,
        t - timedelta(hours=4),
        {"f3": 1.0},
        2,
        -0.01,
        (0,) * 4,
    )
    params = models.fit([row] * 50, t, ("f3",), 50)
    body = {
        "version": "positioning-model.v1",
        "horizon_seconds": 14400,
        "threshold_policy_id": "perp-close-target-method.v1",
        "dynamic_threshold": True,
        "symbols": {
            "BTCUSDT": {
                "threshold_fraction": 0.005,
                "parameters": params,
                "base_tail": [None] * 4 if tails is None else tails,
            }
        },
        "qualification": {
            "qualified": qualified,
            "gates": {str(i): qualified for i in range(1, 6)},
        },
    }
    body["parameter_sha256"] = hashlib.sha256(
        json.dumps(body["symbols"], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    path = tmp_path / "model.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("qualified", [False, True])
def test_frozen_product_fallback_and_target_binding(tmp_path, qualified):
    product = api("packages.kernel.decision_hub_kernel.application.positioning_probability")
    features = api("packages.kernel.decision_hub_kernel.application.positioning_features")
    path, digest = frozen(tmp_path, qualified)
    model = product.load_model(path, expected_sha256=digest)
    f = features.PositioningFeaturesV1(
        datetime(2026, 11, 1, tzinfo=UTC), {"f3": 1.0}, 0.8, 0.1, "none", {}, ()
    )
    base = {"up": 0.10123456789, "neutral": 0.2, "down": 0.69876543211}
    out = product.predict_positioning(
        model, f, symbol="BTCUSDT", base_probabilities=base, threshold_fraction=0.005
    )
    assert out["status"] == ("qualified" if qualified else "not_qualified")
    assert sum(out["probabilities"].values()) == pytest.approx(1)
    if not qualified:
        assert out["probabilities"] == base
    for changes in ({"threshold_fraction": -0.01}, {"horizon_seconds": 86400}):
        kwargs = {"threshold_fraction": 0.005, **changes}
        other = product.predict_positioning(
            model, f, symbol="BTCUSDT", base_probabilities=base, **kwargs
        )
        assert other["status"] == "unavailable"
        assert other["probabilities"] == base


def test_raw_sha_and_parameter_sha_tampering_rejected(tmp_path):
    product = api("packages.kernel.decision_hub_kernel.application.positioning_probability")
    path, digest = frozen(tmp_path, False)
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="sha256"):
        product.load_model(path, expected_sha256=digest)
    body = json.loads(path.read_text())
    body["symbols"]["BTCUSDT"]["threshold_fraction"] = 0.01
    path.write_text(json.dumps(body))
    with pytest.raises(ValueError, match="parameter"):
        product.load_model(path, expected_sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def test_label_uses_path_extrema_and_preserves_hour_gap():
    data = api("research.positioning_model.dataset")
    t = datetime(2024, 1, 31, 20, tzinfo=UTC)
    bars = {
        t + timedelta(hours=i): (100.0, 106.0 if i == 2 else 101.0, 94.0, 100.0) for i in range(5)
    }
    label = data.label_at(bars, t, 4, 0.005)
    assert label == (1, 0.0, (1, 1, 1, 1))
    del bars[t + timedelta(hours=2)]
    assert data.label_at(bars, t, 4, 0.005) is None


def test_funding_gap_cannot_be_treated_as_zero_cost():
    data = api("research.positioning_model.dataset")
    assert hasattr(data, "funding_cost"), "funding gap-aware cost is missing"
    t = datetime(2024, 2, 1, 4, tzinfo=UTC)
    assert data.funding_cost(t, [], set()) is None
    assert data.funding_cost(t, [], {"2024-02-01"}) == 0.0
    assert data.funding_cost(t, [(t + timedelta(hours=4), 0.0001)], {"2024-02-01"}) == 0.0001


def test_dynamic_theta_reclassifies_same_frozen_returns(tmp_path):
    product = api("packages.kernel.decision_hub_kernel.application.positioning_probability")
    features = api("packages.kernel.decision_hub_kernel.application.positioning_features")
    path, digest = frozen(tmp_path, True)
    model = product.load_model(path, expected_sha256=digest)
    f = features.PositioningFeaturesV1(
        datetime(2026, 11, 1, tzinfo=UTC), {"f3": 1.0}, 0.5, 0.5, "none", {}, ()
    )
    out = product.predict_positioning(
        model,
        f,
        symbol="BTCUSDT",
        base_probabilities={"up": 0.2, "neutral": 0.6, "down": 0.2},
        threshold_fraction=0.02,
    )
    assert out["status"] == "qualified"
    assert out["probabilities"]["neutral"] == pytest.approx(0.8)


def test_holdout_attempt_marker_blocks_second_execution_before_label_read(tmp_path):
    import argparse
    import pickle

    runner = api("research.positioning_model.report")
    payload = tmp_path / "development.pkl"
    payload.write_bytes(pickle.dumps({}))
    lock = {
        "source_pins": runner.source_pins(),
        "features_sha256": "a" * 64,
        "development_pickle_sha256": hashlib.sha256(payload.read_bytes()).hexdigest(),
        "symbols": {},
        "parameter_sha256": runner.digest({}),
    }
    (tmp_path / "selection-lock.json").write_text(json.dumps(lock))
    (tmp_path / "holdout-started.json").write_text("{}")
    args = argparse.Namespace(
        output=tmp_path,
        features_sha256="a" * 64,
        features=tmp_path / "does-not-exist.csv",
        data=tmp_path,
    )
    with pytest.raises(FileExistsError):
        runner.holdout(args)


def test_training_requires_twelve_full_months_after_first_valid_sample():
    wf = api("research.positioning_model.walk_forward")
    data = api("research.positioning_model.dataset")
    start = datetime(2022, 1, 2, 4, tzinfo=UTC)
    row = data.Sample(
        "BTCUSDT", start, start + timedelta(hours=4), start, {"f3": 1.0}, 2, -0.01, (0,) * 4
    )
    rows = [
        row,
        replace(
            row,
            as_of=datetime(2023, 1, 1, tzinfo=UTC),
            label_end=datetime(2023, 1, 1, 4, tzinfo=UTC),
        ),
        replace(
            row,
            as_of=datetime(2023, 2, 1, tzinfo=UTC),
            label_end=datetime(2023, 2, 1, 4, tzinfo=UTC),
        ),
    ]
    predictions, _ = wf.walk_forward(rows)
    assert min(p.sample.as_of for p in predictions) == datetime(2023, 2, 1, tzinfo=UTC)


def test_reported_month_win_fraction_is_actual_not_configured_gate():
    wf = api("research.positioning_model.walk_forward")
    data = api("research.positioning_model.dataset")
    t = datetime(2024, 1, 1, tzinfo=UTC)
    row = data.Sample(
        "BTCUSDT", t, t + timedelta(hours=4), t, {}, 0, 0.01, (0,) * 4, base=(0.6, 0.2, 0.2)
    )
    result = wf.qualify([wf.Prediction(row, (0.2, 0.3, 0.5), (0.1,) * 4, "ok")], [])
    assert result["month_win_fraction"] == 0.0


def test_holdout_rejects_november_without_observing_outcomes():
    wf = api("research.positioning_model.walk_forward")
    data = api("research.positioning_model.dataset")
    t = datetime(2026, 11, 1, tzinfo=UTC)
    row = data.Sample("BTCUSDT", t, t + timedelta(hours=4), t, {}, 0, 0.01, (0,) * 4)
    params = {"features": ["f3"], "cuts": {"f3": []}, "cells": {}, "k": 50}
    with pytest.raises(ValueError, match="holdout"):
        wf.predict_locked({"BTCUSDT": {"parameters": params}}, [row])


@pytest.mark.parametrize("qualified", [False, True])
@pytest.mark.parametrize("tails", [(None,) * 4, (0.1, None, 0.2, None)])
def test_product_contract_exposes_named_reference_probabilities(tmp_path, qualified, tails):
    product = api("packages.kernel.decision_hub_kernel.application.positioning_probability")
    features = api("packages.kernel.decision_hub_kernel.application.positioning_features")
    path, digest = frozen(tmp_path, qualified, tails)
    model = product.load_model(path, expected_sha256=digest)
    f = features.PositioningFeaturesV1(
        datetime(2026, 11, 1, tzinfo=UTC), {"f3": 1.0}, 0.5, 0.5, "none", {}, ()
    )
    base = {"up": 0.2, "neutral": 0.6, "down": 0.2}
    out = product.predict_positioning(
        model, f, symbol="BTCUSDT", base_probabilities=base, threshold_fraction=0.005
    )
    assert isinstance(out["probabilities"], dict)
    assert set(out["probabilities"]) == {"up", "neutral", "down"}
    assert "reference_probabilities" in out, "top-level reference mapping is required"
    assert isinstance(out["reference_probabilities"], dict)
    assert out["reference_probabilities"] == out["conditional_reference"]["probabilities"]
    reference = out["conditional_reference"]["tail"]
    for key, prior in zip(("up_3pct", "down_3pct", "up_5pct", "down_5pct"), tails, strict=True):
        assert (
            reference[key] is None if prior is None else reference[key] == pytest.approx(prior / 2)
        )
        if prior is None:
            assert out["tail"][key] is None


def test_interface_lock_cannot_hide_training_source_changes(tmp_path):
    runner = api("research.positioning_model.report")
    assert hasattr(runner, "freeze_matches"), "explicit interface-only lock verification is missing"
    pins = runner.source_pins()
    old = dict(pins)
    product = next(path for path in pins if path.endswith("positioning_probability.py"))
    old[product] = "0" * 64
    lock = {"source_pins": old}
    path = tmp_path / "selection-lock.json"
    path.write_text(json.dumps(lock))
    assert runner.freeze_matches(tmp_path, lock) is False
    interface = {
        "parent_lock_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "source_pins": pins,
    }
    (tmp_path / "interface-lock.json").write_text(json.dumps(interface))
    assert runner.freeze_matches(tmp_path, lock) is True
    training = next(p for p in old if p.endswith("models.py"))
    old[training] = "0" * 64
    path.write_text(json.dumps(lock))
    interface["parent_lock_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    (tmp_path / "interface-lock.json").write_text(json.dumps(interface))
    assert runner.freeze_matches(tmp_path, lock) is False


@pytest.mark.parametrize("tail", [[0.1] * 3, [-0.1] * 4, [1.1] * 4, [float("nan")] * 4])
def test_frozen_baseline_tail_validation(tmp_path, tail):
    product = api("packages.kernel.decision_hub_kernel.application.positioning_probability")
    path, _ = frozen(tmp_path, False, tail)
    with pytest.raises(ValueError):
        product.load_model(path, expected_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
