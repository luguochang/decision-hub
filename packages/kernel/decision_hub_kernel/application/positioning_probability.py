"""Frozen JSON inference only. Training code is deliberately outside the product."""

from __future__ import annotations

import hashlib
import json
import math
from bisect import bisect_left, bisect_right
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .positioning_features import PositioningFeaturesV1

_LABELS = ("up", "neutral", "down")
_TAILS = ("up_3pct", "down_3pct", "up_5pct", "down_5pct")


def _digest(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class PositioningModelV1:
    version: str
    payload: dict[str, Any]
    sha256: str


def load_model(path: Path, *, expected_sha256: str) -> PositioningModelV1:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("positioning_model_raw_sha256_mismatch")
    body = json.loads(raw)
    if _digest(body["symbols"]) != body["parameter_sha256"]:
        raise ValueError("positioning_model_parameter_sha256_mismatch")
    if (
        body["version"] != "positioning-model.v1"
        or body["horizon_seconds"] != 14400
        or body.get("threshold_policy_id") != "perp-close-target-method.v1"
        or body.get("dynamic_threshold") is not True
    ):
        raise ValueError("positioning_model_contract_invalid")
    _validate_parameters(body["symbols"])
    return PositioningModelV1(body["version"], body, expected_sha256)


def _validate_parameters(symbols: dict[str, Any]) -> None:
    for symbol, entry in symbols.items():
        if symbol not in ("BTCUSDT", "ETHUSDT"):
            raise ValueError("positioning_model_symbol_invalid")
        baseline = entry.get("base_tail", [None] * 4)
        if not isinstance(baseline, list) or len(baseline) != 4 or any(
            value is not None
            and (
                not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not 0 <= value <= 1
            )
            for value in baseline
        ):
            raise ValueError("positioning_model_base_tail_invalid")
        p = entry["parameters"]
        if (
            len(p["features"]) not in (1, 2)
            or len(set(p["features"])) != len(p["features"])
            or any(f not in ("f2", "f3", "f4") for f in p["features"])
            or p["min_cell"] != 30
            or p["k"] <= 0
        ):
            raise ValueError("positioning_model_parameters_invalid")
        if datetime.fromisoformat(p["training_cutoff"]).utcoffset() is None:
            raise ValueError("positioning_model_cutoff_timezone_required")
        for cell in p["cells"].values():
            values = cell["returns"]
            if (
                cell["n"] != len(values)
                or values != sorted(values)
                or not all(math.isfinite(v) and v > -1 for v in values)
                or len(cell["tails"]) != 4
                or any(not 0 <= v <= len(values) for v in cell["tails"])
            ):
                raise ValueError("positioning_model_cell_invalid")


def _estimate(
    params: dict[str, Any],
    values: dict[str, Any],
    base: dict[str, Any],
    theta: float,
    tails: tuple[Any, ...],
):
    parts = []
    for name in params["features"]:
        value = values.get(name)
        if value is None:
            return base, tails, "missing_features"
        if name == "f2":
            if value not in ("up_oi_up", "up_oi_down", "down_oi_up", "down_oi_down"):
                return base, tails, "missing_features"
            parts.append(value)
        else:
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                return base, tails, "missing_features"
            parts.append(str(bisect_right(params["cuts"][name], value)))
    cell = params["cells"].get("|".join(parts))
    if cell is None or cell["n"] < 30:
        return base, tails, "insufficient_sample"
    n, k, returns = cell["n"], params["k"], cell["returns"]
    down, upper = bisect_left(returns, -theta), bisect_right(returns, theta)
    counts = (n - upper, upper - down, down)
    p = {key: (count + k * base[key]) / (n + k) for key, count in zip(_LABELS, counts, strict=True)}
    tail = tuple(
        None if prior is None else (count + k * prior) / (n + k)
        for count, prior in zip(cell["tails"], tails, strict=True)
    )
    return p, tail, "ok"


def _request_reason(
    entry: dict[str, Any] | None, features: PositioningFeaturesV1, theta: float, horizon: int
) -> str:
    if horizon != 14400:
        return "horizon_mismatch"
    if not math.isfinite(theta) or theta <= 0:
        return "threshold_invalid"
    if entry is None:
        return "symbol_unavailable"
    if features.as_of.utcoffset() is None or features.as_of < datetime.fromisoformat(
        entry["parameters"]["training_cutoff"]
    ):
        return "before_training_cutoff"
    return "ok"


def predict_positioning(
    model: PositioningModelV1,
    features: PositioningFeaturesV1,
    *,
    symbol: str,
    base_probabilities: Mapping[str, float],
    threshold_fraction: float,
    horizon_seconds: int = 14400,
) -> dict[str, object]:
    base = dict(base_probabilities)
    if (
        set(base) != set(_LABELS)
        or any(not math.isfinite(v) or not 0 <= v <= 1 for v in base.values())
        or abs(sum(base.values()) - 1) > 1e-8
    ):
        raise ValueError("positioning_base_probabilities_invalid")
    entry = model.payload["symbols"].get(symbol)
    reason = _request_reason(entry, features, threshold_fraction, horizon_seconds)
    tails = tuple(entry.get("base_tail", [None] * 4)) if entry else (None,) * 4
    conditional, estimate_tail = base, tails
    if reason == "ok" and entry is not None:
        conditional, estimate_tail, reason = _estimate(
            entry["parameters"],
            features.values,
            base,
            threshold_fraction,
            tails,
        )
    evidence = model.payload["qualification"]
    qualified = evidence.get("qualified") is True and all(
        evidence.get("gates", {}).get(str(i)) is True for i in range(1, 6)
    )
    status = ("qualified" if qualified else "not_qualified") if reason == "ok" else "unavailable"
    inputs = {
        "symbol": symbol,
        "as_of": features.as_of.isoformat(),
        "values": features.values,
        "threshold": threshold_fraction if math.isfinite(threshold_fraction) else None,
        "horizon": horizon_seconds,
        "base": base,
        "model_sha256": model.sha256,
    }
    return {
        "status": status,
        "model_version": model.version,
        "probabilities": conditional if status == "qualified" else base,
        "reference_probabilities": conditional,
        "tail": dict(zip(_TAILS, estimate_tail if status == "qualified" else tails, strict=True)),
        "conditional_reference": {
            "probabilities": conditional,
            "tail": dict(zip(_TAILS, estimate_tail, strict=True)),
        },
        "state": features.state,
        "crowding": {"long": features.long_crowding, "short": features.short_crowding},
        "as_of": features.as_of.isoformat(),
        "input_sha256": _digest(inputs),
        "reason": "条件模型未通过验证" if status == "not_qualified" else reason,
    }
