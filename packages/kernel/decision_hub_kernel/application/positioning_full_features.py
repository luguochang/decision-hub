"""Compose full live features while leaving the immutable V1 proxy untouched."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from pydantic import JsonValue

from ..ports.positioning_full import (
    FundingFeaturesV2,
    PositioningFullFeaturesV2,
    State,
    Truth,
    full_thresholds,
)
from .positioning_features import PositioningFeaturesV1


def _and(*values: bool | None) -> Truth:
    return "false" if False in values else "unknown" if None in values else "true"


def _number(values: Mapping[str, float | str | None], key: str) -> float | None:
    value = values.get(key)
    return value if isinstance(value, float) else None


def _crowding(
    values: Mapping[str, float | str | None],
    bonus: float,
) -> dict[Literal["long", "short"], float | None]:
    pct, account, oi = (
        _number(values, key) for key in ("f3_percentile", "f4", "f1_24h_percentile")
    )
    if None in (pct, account, oi) or values.get("f3") is None or values.get("f2") is None:
        return {"long": None, "short": None}
    assert pct is not None and account is not None and oi is not None
    return {
        "long": min(1.0, (pct + account + oi) / 3 + bonus * (values["f2"] == "down_oi_up")),
        "short": min(1.0, (2 - pct - account + oi) / 3 + bonus * (values["f2"] == "up_oi_up")),
    }


def _conditions(
    values: Mapping[str, float | str | None],
    crowding: Mapping[Literal["long", "short"], float | None],
    confirmation: Mapping[str, JsonValue],
    cfg: Mapping[str, float],
) -> dict[State, Truth]:
    funding, previous, oi = (
        _number(values, key) for key in ("funding", "funding_previous_24h", "f1_24h")
    )
    long, short = crowding["long"], crowding["short"]
    liquidation = {"true": True, "false": False}.get(str(confirmation.get("truth")))
    dv, rv, level = (_number(values, key) for key in ("f9", "rv_percentile", "oi_percentile"))
    return {
        "C": _and(
            oi <= -cfg["deleveraging_drop"] if oi is not None else None,
            funding < 0 if funding is not None else None,
            previous >= 0 if previous is not None else None,
            liquidation,
        ),
        "A": _and(
            long >= cfg["crowding_high"] if long is not None else None,
            funding > 0 if funding is not None else None,
        ),
        "B": _and(
            short >= cfg["crowding_high"] if short is not None else None,
            funding < 0 if funding is not None else None,
        ),
        "D": _and(
            dv < cfg["compression_low"] if dv is not None else None,
            rv < cfg["compression_low"] if rv is not None else None,
            level > cfg["compression_oi_high"] if level is not None else None,
        ),
    }


def compose_full_features(
    legacy: PositioningFeaturesV1,
    funding: FundingFeaturesV2,
    liquidation_confirmation: dict[str, JsonValue],
) -> PositioningFullFeaturesV2:
    if legacy.as_of != funding.as_of:
        raise ValueError("positioning_full_feature_cutoff_mismatch")
    cfg, values = full_thresholds(), dict(legacy.values)
    for key in ("f3", "f3_percentile", "funding", "funding_previous_24h"):
        values[key] = getattr(funding, key)
    crowding = _crowding(values, cfg["quadrant_bonus"])
    conditions = _conditions(values, crowding, liquidation_confirmation, cfg)
    state: State | Literal["none", "unknown"] = (
        "unknown" if "unknown" in conditions.values() else "none"
    )
    for label in conditions:
        if conditions[label] == "true":
            state = label
            break
    missing_set = {key for key, value in values.items() if value is None}
    missing_set.update(funding.missing)
    if conditions["C"] == "unknown" and liquidation_confirmation.get("truth") != "true":
        missing_set.add("liquidation_confirmation")
    missing = tuple(sorted(missing_set))
    return PositioningFullFeaturesV2(
        as_of=legacy.as_of,
        values=values,
        crowding=crowding,
        state=state,
        state_conditions=conditions,
        missing=missing,
        funding=funding,
        liquidation_confirmation=liquidation_confirmation,
    )
