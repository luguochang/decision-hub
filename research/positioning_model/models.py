"""Train-only M1 distributions; raw return CDF supports the live target theta."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta
from typing import Any

from .dataset import Sample

FEATURES = (("f3",), ("f4",), ("f2",), ("f3", "f4"), ("f3", "f2"), ("f4", "f2"))
K_VALUES = (25, 50, 100)
MIN_CELL = 30


def cell_key(
    features: dict[str, Any], names: tuple[Any, ...] | list[str], cuts: dict[str, Any]
) -> str | None:
    values = []
    for name in names:
        value = features.get(name)
        if value is None:
            return None
        if name == "f2":
            if value not in ("up_oi_up", "up_oi_down", "down_oi_up", "down_oi_down"):
                return None
            values.append(str(value))
        else:
            values.append(str(bisect_right(cuts[name], float(value))))
    return "|".join(values)


def fit(rows: list[Sample], cutoff: datetime, names: tuple[str, ...], k: int) -> dict[str, Any]:
    train = [
        r for r in rows if r.label_end <= cutoff and r.as_of < cutoff and r.published_at <= r.as_of
    ]
    cuts = {}
    for name in names:
        if name == "f2":
            continue
        values = sorted(
            float(value)
            for r in train
            for value in [r.features.get(name)]
            if r.as_of >= cutoff - timedelta(days=90) and isinstance(value, (int, float))
        )
        cuts[name] = (
            [values[min(len(values) - 1, int(len(values) * q / 5))] for q in range(1, 5)]
            if values
            else []
        )
    cells: dict[str, Any] = {}
    for row in train:
        key = cell_key(row.features, names, cuts)
        if key is None:
            continue
        cell = cells.setdefault(key, {"n": 0, "returns": [], "tails": [0] * 4})
        cell["n"] += 1
        cell["returns"].append(row.return4)
        cell["tails"] = [a + b for a, b in zip(cell["tails"], row.tail4, strict=True)]
    for cell in cells.values():
        cell["returns"].sort()
    return {
        "features": list(names),
        "k": k,
        "min_cell": MIN_CELL,
        "cuts": cuts,
        "cells": cells,
        "training_cutoff": cutoff.isoformat(),
    }


def estimate(
    model: dict[str, Any],
    features: dict[str, Any],
    base: tuple[float, ...],
    theta: float = 0.005,
    base_tail: tuple[float, ...] = (0.5,) * 4,
):
    key = cell_key(features, model["features"], model["cuts"])
    cell = model["cells"].get(key) if key is not None else None
    reason = "missing_features" if key is None else "insufficient_sample"
    if cell is None or cell["n"] < MIN_CELL:
        return base, base_tail, reason
    n, k, returns = cell["n"], model["k"], cell["returns"]
    down, upper = bisect_left(returns, -theta), bisect_right(returns, theta)
    counts = (n - upper, upper - down, down)
    probabilities = tuple(
        (count + k * prior) / (n + k) for count, prior in zip(counts, base, strict=True)
    )
    tails = tuple(
        (count + k * prior) / (n + k) for count, prior in zip(cell["tails"], base_tail, strict=True)
    )
    return probabilities, tails, "ok"
