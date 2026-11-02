"""Validate full observations independently of the frozen M1 inference input."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..ports.positioning_full import PositioningFullFeaturesV2, full_thresholds_sha256


def _time(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError("positioning_full_timezone_required")
    return result


def _verify_times(value: dict[str, Any], at: datetime, symbol: str) -> None:
    funding = value["funding"]
    if _time(funding["as_of"]) != at:
        raise ValueError("positioning_full_funding_cutoff_mismatch")
    for venue in funding["per_venue"].values():
        if venue.get("coverage_end") and _time(venue["coverage_end"]) > at:
            raise ValueError("positioning_full_funding_reference_future")
    confirmation = value["liquidation_confirmation"]
    if confirmation["truth"] == "true":
        evidence = confirmation["evidence"]
        start, end = _time(evidence["window_start"]), _time(evidence["window_end"])
        if (evidence["symbol"] != symbol or _time(evidence["known_at"]) > at
                or end > at or start < at - timedelta(hours=24)
                or end - start != timedelta(hours=1)):
            raise ValueError("positioning_full_confirmation_time_or_scope_mismatch")


def _verify_basis(proof: dict[str, Any], value: dict[str, Any], symbol: str) -> None:
    expected = dict(
        scope_id="positioning:" + symbol,
        features=value["values"], long_crowding=value["crowding"]["long"],
        short_crowding=value["crowding"]["short"], state=value["state"],
        state_conditions=value["state_conditions"])
    basis = proof.get("risk_basis", {})
    if (_time(basis["data_as_of"]) != _time(value["as_of"])
            or any(basis.get(key) != content for key, content in expected.items())):
        raise ValueError("positioning_full_risk_projection_mismatch")


def verify_live_observation(value: dict[str, Any], *, cutoff: datetime, symbol: str) -> None:
    if (value.get("schema_version") != "positioning-full-features.v2"
            or value.get("feature_semantics") != "positioning-live-full.v2"):
        raise ValueError("positioning_full_semantics_invalid")
    timestamp = _time(value["as_of"])
    if timestamp > cutoff:
        raise ValueError("positioning_full_future")
    raw = Path(value["input_ref"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != value["input_sha256"]:
        raise ValueError("positioning_full_input_hash_mismatch")
    proof = json.loads(raw)
    projection = {key: content for key, content in value.items()
                  if key not in ("input_ref", "input_sha256")}
    if proof.get("live_observation") != projection:
        raise ValueError("positioning_full_projection_mismatch")
    _verify_basis(proof, value, symbol)
    PositioningFullFeaturesV2.model_validate({key: content for key, content in projection.items()
                                             if key != "config_sha256"})
    if value.get("config_sha256") != full_thresholds_sha256():
        raise ValueError("positioning_full_config_hash_mismatch")
    _verify_times(value, timestamp, symbol)
