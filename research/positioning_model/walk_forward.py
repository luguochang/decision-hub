"""Monthly walk-forward; October cannot enter selection or development scoring."""

from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .dataset import END, HOLDOUT, Sample
from .models import FEATURES, K_VALUES, estimate, fit

GATES: dict[str, Any] = {
    "bootstrap_repetitions": 1000,
    "month_win_fraction_required": 0.6,
    "calibration_max_gap": 0.08,
    "calibration_min_bin": 50,
    "min_training_months": 12,
    "min_cell": 30,
}


@dataclass(frozen=True)
class Prediction:
    sample: Sample
    probabilities: tuple[float, ...]
    tails: tuple[float, ...]
    reason: str


def month(t: datetime, offset: int = 0) -> datetime:
    index = t.year * 12 + t.month - 1 + offset
    return t.replace(
        year=index // 12, month=index % 12 + 1, day=1, hour=0, minute=0, second=0, microsecond=0
    )


def loss(p: tuple[float, ...], label: int) -> float:
    return -math.log(max(1e-15, p[label]))


def training_ready(rows: list[Sample]) -> datetime:
    first = min(r.as_of for r in rows)
    return month(first, 12 + int(first != month(first)))


def select(rows: list[Sample], cutoff: datetime):
    """One chronological inner month, always wholly inside outer training."""
    eligible = [r for r in rows if r.label_end <= cutoff and r.published_at <= r.as_of]
    inner = month(cutoff, -1)
    if not eligible or inner < training_ready(eligible):
        return ("f3",), 50
    validation = [r for r in eligible if inner <= r.as_of < cutoff]
    if not validation:
        return ("f3",), 50
    results: list[tuple[float, tuple[str, ...], int, float]] = []
    for names in FEATURES:
        for k in K_VALUES:
            model = fit(eligible, inner, names, k)
            losses = [
                loss(estimate(model, r.features, r.base, r.threshold, r.base_tail)[0], r.label)
                for r in validation
            ]
            score = sum(losses) / len(losses)
            se = math.sqrt(
                sum((value - score) ** 2 for value in losses)
                / max(1, len(losses) - 1)
                / len(losses)
            )
            results.append((score, names, k, se))
    best = min(results, key=lambda item: item[0])
    candidates = [item for item in results if item[0] <= best[0] + best[3]]
    # One-standard-error rule prefers a single feature when pair gains are noisy.
    _, names, k, _ = min(
        candidates, key=lambda item: (len(item[1]), item[0], FEATURES.index(item[1]), item[2])
    )
    return names, k


def _predict(model: dict[str, Any], row: Sample) -> Prediction:
    p, tails, reason = estimate(model, row.features, row.base, row.threshold, row.base_tail)
    return Prediction(row, p, tails, reason)


def walk_forward(rows: list[Sample]):
    if any(r.as_of >= HOLDOUT for r in rows):
        raise ValueError("holdout_must_not_enter_walk_forward")
    output, selections = [], []
    for symbol in sorted({r.symbol for r in rows}):
        source = [r for r in rows if r.symbol == symbol]
        first = training_ready(source)
        for cutoff in sorted({month(r.as_of) for r in source if r.as_of >= first}):
            names, k = select(source, cutoff)
            model = fit(source, cutoff, names, k)
            output.extend(_predict(model, r) for r in source if month(r.as_of) == cutoff)
            selections.append(
                {
                    "symbol": symbol,
                    "month": cutoff.isoformat(),
                    "features": list(names),
                    "k": k,
                    "training_count": sum(r.label_end <= cutoff for r in source),
                }
            )
    return output, selections


def final_models(rows: list[Sample]) -> dict[str, Any]:
    if any(r.as_of >= HOLDOUT for r in rows):
        raise ValueError("holdout_in_training")
    output = {}
    for symbol in sorted({r.symbol for r in rows}):
        source = [r for r in rows if r.symbol == symbol]
        names, k = select(source, HOLDOUT)
        output[symbol] = {"parameters": fit(source, HOLDOUT, names, k)}
    return output


def predict_locked(models: dict[str, Any], holdout: list[Sample]) -> list[Prediction]:
    if any(not HOLDOUT <= r.as_of < END for r in holdout):
        raise ValueError("non_october_holdout_row")
    return [_predict(models[r.symbol]["parameters"], r) for r in holdout]


def predict_holdout(train: list[Sample], holdout: list[Sample]):
    return predict_locked(final_models(train), holdout)


def metrics(predictions: list[Prediction]) -> dict[str, Any]:
    if not predictions:
        return {"n": 0, "log_loss": None, "base_log_loss": None}
    n = len(predictions)
    return {
        "n": n,
        "log_loss": sum(loss(p.probabilities, p.sample.label) for p in predictions) / n,
        "base_log_loss": sum(loss(p.sample.base, p.sample.label) for p in predictions) / n,
        "brier": sum(
            sum((v - int(i == p.sample.label)) ** 2 for i, v in enumerate(p.probabilities))
            for p in predictions
        )
        / n,
        "base_brier": sum(
            sum((v - int(i == p.sample.label)) ** 2 for i, v in enumerate(p.sample.base))
            for p in predictions
        )
        / n,
        "tail_brier": [
            sum((p.tails[i] - p.sample.tail4[i]) ** 2 for p in predictions) / n for i in range(4)
        ],
        "base_tail_brier": [
            sum((p.sample.base_tail[i] - p.sample.tail4[i]) ** 2 for p in predictions) / n
            for i in range(4)
        ],
        "fallback_n": sum(p.reason != "ok" for p in predictions),
    }


def bootstrap(predictions: list[Prediction], seed: int = 739) -> dict[str, Any]:
    blocks: dict[str, list[float]] = defaultdict(list)
    for p in predictions:
        blocks[p.sample.as_of.strftime("%Y-%m")].append(
            loss(p.probabilities, p.sample.label) - loss(p.sample.base, p.sample.label)
        )
    aggregates = [(sum(v), len(v)) for v in blocks.values()]
    if not aggregates:
        return {"difference": None, "ci95": [None, None], "passes": False}
    rng, draws = random.Random(seed), []
    for _ in range(GATES["bootstrap_repetitions"]):
        selected = rng.choices(aggregates, k=len(aggregates))
        draws.append(sum(s for s, _ in selected) / sum(n for _, n in selected))
    draws.sort()
    delta = sum(s for s, _ in aggregates) / sum(n for _, n in aggregates)
    return {
        "difference": delta,
        "ci95": [draws[24], draws[974]],
        "passes": delta < 0 and draws[974] < 0,
        "months": len(aggregates),
    }


def reliability(predictions: list[Prediction]) -> list[dict[str, Any]]:
    output = []
    for index, label in enumerate(("up", "neutral", "down")):
        for bucket in range(10):
            group = [p for p in predictions if min(9, int(p.probabilities[index] * 10)) == bucket]
            if not group:
                continue
            predicted = sum(p.probabilities[index] for p in group) / len(group)
            actual = sum(p.sample.label == index for p in group) / len(group)
            output.append(
                {
                    "class": label,
                    "bin": bucket,
                    "n": len(group),
                    "predicted": predicted,
                    "actual": actual,
                    "gap": abs(predicted - actual),
                }
            )
    return output


def qualify(development: list[Prediction], holdout: list[Prediction]) -> dict[str, Any]:
    pooled = bootstrap(development)
    by_symbol = {
        s: bootstrap([p for p in development if p.sample.symbol == s])
        for s in ("BTCUSDT", "ETHUSDT")
    }
    bins = reliability(development)
    months = sorted({month(p.sample.as_of) for p in development})
    wins = sum(
        metrics([p for p in development if month(p.sample.as_of) == t])["log_loss"]
        < metrics([p for p in development if month(p.sample.as_of) == t])["base_log_loss"]
        for t in months
    )
    final = metrics(holdout)
    gates = {
        "1": pooled["passes"],
        "2": all(v["passes"] for v in by_symbol.values()),
        "3": bool(months) and wins / len(months) >= GATES["month_win_fraction_required"],
        "4": bool(bins)
        and all(
            b["gap"] <= GATES["calibration_max_gap"]
            for b in bins
            if b["n"] >= GATES["calibration_min_bin"]
        ),
        "5": final["n"] > 0 and final["log_loss"] <= final["base_log_loss"],
    }
    return {
        "qualified": all(gates.values()),
        "gates": gates,
        "pooled": pooled,
        "by_symbol": by_symbol,
        "months_won": wins,
        "months": len(months),
        "month_win_fraction": wins / len(months) if months else 0,
        "reliability": bins,
        "holdout": final,
        **GATES,
    }
