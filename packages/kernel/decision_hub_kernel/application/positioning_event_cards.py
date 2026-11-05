"""Read-only, point-in-time event projection from frozen public material."""

import math
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

from .positioning_event_catalog import CatalogEntry, grade_from_measurement, load_catalog
from .positioning_event_coverage import audit_coverage, load_coverage_manifest
from .positioning_event_material import read_event_coverage_manifest, read_event_material
from .positioning_event_timing import (
    calendar_sort_key,
    calendar_visible,
    timestamp,
    timing_bounds,
    timing_fields,
    validate_stage_relations,
)

PROTECTION = "公布前控制杠杆和仓位；等待实际值与价格确认，缺少方向证据时保持观望。"


def _target_threshold(row: dict[str, Any]) -> float | None:
    value = row.get("threshold_fraction")
    if (
        row.get("threshold_policy_id") != "perp-close-target-method.v1"
        or isinstance(value, bool)
        or not isinstance(value, (int, float, str))
    ):
        return None
    try:
        threshold = float(value)
    except ValueError:
        return None
    return threshold if math.isfinite(threshold) and threshold > 0 else None


def _simple_return(row: dict[str, Any]) -> float | None:
    value = row.get("btc_4h_simple_return", row.get("btc_4h_log_return"))
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    try:
        change = float(value) if "btc_4h_simple_return" in row else math.expm1(value)
    except OverflowError:
        return None
    return change if math.isfinite(change) and change > -1 else None


def _public_surprises(
    history: list[dict[str, Any]],
    family: str,
    as_of: datetime,
    gaps: list[str] | None = None,
) -> list[dict[str, Any]]:
    rows = {}
    for row in history:
        if (
            row.get("family") != family
            or not row.get("source_url", "").startswith("https://")
            or not row.get("consensus_source_url", "").startswith("https://")
            or timestamp(row["known_at"]) > as_of
            or timestamp(row["scheduled_at"]) + timedelta(hours=4) > as_of
            or timestamp(row["consensus_known_at"]) >= timestamp(row["scheduled_at"])
        ):
            continue
        threshold = _target_threshold(row)
        if threshold is None:
            if gaps is not None and "target_threshold_missing_or_invalid" not in gaps:
                gaps.append("target_threshold_missing_or_invalid")
            continue
        actual, expected = row.get("actual_value"), row.get("expected_value")
        change, tolerance = _simple_return(row), row.get("surprise_tolerance")
        if not all(
            isinstance(v, (int, float)) and math.isfinite(v)
            for v in (actual, expected, change, tolerance)
        ):
            continue
        actual, expected = cast(float, actual), cast(float, expected)
        change, tolerance = cast(float, change), cast(float, tolerance)
        if tolerance < 0:
            continue
        surprise = actual - expected
        scenario = (
            "above" if surprise > tolerance else "below" if surprise < -tolerance else "in_line"
        )
        outcome = "up" if change > threshold else "down" if change < -threshold else "neutral"
        rows[row["event_key"]] = row | dict(scenario=scenario, outcome=outcome)
    return list(rows.values())


def _scenario_probabilities(
    history: list[dict[str, Any]],
    family: str,
    as_of: datetime,
    gaps: list[str] | None = None,
) -> list[dict[str, Any]]:
    rows = _public_surprises(history, family, as_of, gaps)
    base = (
        {
            name: sum(r["outcome"] == name for r in rows) / len(rows)
            for name in ("up", "neutral", "down")
        }
        if len(rows) >= 12
        else None
    )
    result = []
    for name in ("above", "in_line", "below"):
        subset = [r for r in rows if r["scenario"] == name]
        probs = None
        if base is not None and len(subset) >= 3:
            probs = {
                key: (sum(r["outcome"] == key for r in subset) + 10 * prior) / (len(subset) + 10)
                for key, prior in base.items()
            }
        result.append(
            dict(scenario=name, sample_count=len(subset), probabilities=probs, action=PROTECTION)
        )
    return result


def _measurement(entry: CatalogEntry, material: dict[str, Any], cutoff: datetime) -> dict[str, Any]:
    value = material.get("measurements", {}).get(entry.family, {})
    if not value.get("known_at") or timestamp(value["known_at"]) > cutoff:
        return dict(
            measured_grade=None,
            measured_vol_ratio=None,
            sample_count=0,
            average_btc_impact=None,
            coverage=entry.coverage,
        )
    fields = {
        key: value[key]
        for key in (
            "measured_grade",
            "measured_vol_ratio",
            "sample_count",
            "average_btc_impact",
            "coverage",
        )
    }
    fields["measured_grade"] = grade_from_measurement(
        fields["measured_vol_ratio"], fields["sample_count"]
    )
    return fields


def _consensus_available(consensus: dict[str, Any], as_of: datetime, scheduled: datetime) -> bool:
    return bool(consensus and consensus.get('value') is not None
                and consensus.get('source_url', '').startswith('https://')
                and timestamp(consensus['known_at']) <= min(as_of, scheduled))


def validate_event_title(value: Any) -> str:
    """Only bounded, single-line source labels may replace a catalog title."""
    if (not isinstance(value, str) or not value.strip() or len(value) > 160
        or any(unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp") for char in value)):
        raise ValueError("event_title_invalid")
    return value


def _card_state(timing: dict[str, Any], as_of: datetime, scheduled: datetime,
                end: datetime | None, due: datetime | None, available: bool,
                scenarios: list[dict[str, Any]]) -> str:
    if timing["time_precision"] != "exact":
        return ("window_open" if timing["time_precision"] == "window" and scheduled <= as_of
                and (end is None or end > as_of) else "released" if
                timing["time_precision"] == "window" and end is not None and end <= as_of
                else "calendar_only")
    if due is not None and as_of < due:
        return "not_due"
    if as_of >= scheduled:
        return "released"
    if available and all(s["probabilities"] is not None for s in scenarios):
        return "scenario_estimate"
    return "volatility_only"


def _card(
    entry: CatalogEntry,
    event: dict[str, Any],
    material: dict[str, Any],
    as_of: datetime,
) -> dict[str, Any]:
    timing = timing_fields(event)
    exact = timing["time_precision"] == "exact"
    scheduled, end = timing_bounds(event)
    due = scheduled - timedelta(hours=72) if exact else None
    election = entry.family == "us_federal_election"
    consensus = event.get("consensus") or {}
    available = exact and not election and _consensus_available(consensus, as_of, scheduled)
    gaps = list(event.get("gaps", [])) + ([] if available else ["expected_unknown"])
    scenarios = _scenario_probabilities(
        material.get("surprise_history", []), entry.family, as_of, gaps
    ) if exact and not election and "phase_measurement_unavailable" not in gaps else []
    if not available:
        scenarios = [s | {"probabilities": None} for s in scenarios]
    state = _card_state(timing, as_of, scheduled, end, due, available, scenarios)
    measurement = _measurement(entry, material, as_of)
    if "phase_measurement_unavailable" in gaps:
        measurement = dict(measured_grade=None, measured_vol_ratio=None, sample_count=0,
                           coverage={"status": "phase_not_measured"})
    measured = measurement.get("measured_grade", entry.measured_grade)
    if not scenarios or any(s["probabilities"] is None for s in scenarios):
        gaps.append("insufficient_sample")
    if measured is None:
        gaps.append("volatility_measurement_insufficient")
    return dict(
        event_key=event["event_key"],
        family=entry.family,
        title=validate_event_title(event["event_title"]) if "event_title" in event else entry.title,
        phase=event.get("phase"),
        **timing,
        known_at=timestamp(event["known_at"]).isoformat(),
        source_url=event["source_url"],
        grade=measured,
        requested_grade=entry.requested_grade,
        card_state=state,
        due_at=due.isoformat() if due else None,
        consensus_value=consensus["value"] if available else None,
        consensus_source_url=consensus["source_url"] if available else None,
        consensus_known_at=timestamp(consensus["known_at"]).isoformat() if available else None,
        consensus_status="public_consensus" if available else "expected_unknown",
        probabilities=None,
        scenarios=scenarios,
        volatility_context=dict(
            measured_vol_ratio=measurement.get("measured_vol_ratio"),
            sample_count=measurement.get("sample_count", 0),
            coverage=measurement.get("coverage", entry.coverage),
        ),
        dvol=None,
        crowding=None,
        protective_guidance=_guidance(event),
        gaps=gaps,
    )


def _guidance(event: dict[str, Any]) -> str:
    if event.get("family") == "us_federal_election":
        return ("机制假设：财政与监管预期、利率与美元预期及风险偏好可能传导至加密资产；"
                "未验证影响方向或强度，方向概率未知。关票后非正式结果、计票核对与认证分阶段，"
                "进度及完成时刻未核验；关票时间不代表结果公布时间。")
    if event.get("derived_rule"):
        return PROTECTION + " 此日程按官网公开到期规则推导，并非逐日公告。"
    if "known_press_conference_only" in event.get("gaps", []):
        return PROTECTION + " 当前时刻对应已确认发布会；决议公布时刻尚未知。"
    return PROTECTION


def event_dashboard(
    catalog: list[CatalogEntry],
    material: dict[str, Any],
    as_of: datetime,
    coverage_manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cutoff = timestamp(as_of)
    entries = {r.family: r for r in catalog}
    known_events = [
        e
        for e in material.get("events", [])
        if e.get("family") in entries
        and timestamp(e["known_at"]) <= cutoff
        and e.get("source_url", "").startswith("https://")
    ]
    events = [e for e in known_events if calendar_visible(e, cutoff)]
    validate_stage_relations(events)
    cards = [_card(entries[e["family"]], e, material, cutoff) for e in events]
    cards.sort(key=calendar_sort_key)
    projected = [r.model_dump() | _measurement(r, material, cutoff) for r in catalog]
    covered = {e["family"] for e in events
               if (end := timing_bounds(e)[1]) is None or end >= cutoff}
    return dict(
        schema_version="positioning-events.v1",
        as_of=cutoff.isoformat(),
        catalog=projected,
        events=cards,
        uncovered_families=sorted(set(entries) - covered),
        coverage_audit=audit_coverage(catalog, known_events,
            load_coverage_manifest() if coverage_manifest is None else coverage_manifest, cutoff),
    )


def read_event_dashboard(as_of: datetime, material_path: Path | None = None) -> dict[str, Any]:
    material, _path = read_event_material(material_path)
    return event_dashboard(load_catalog(), material, as_of,
                           coverage_manifest=read_event_coverage_manifest(material))
