"""Independent, source-reviewed requirements can name events outside the catalog."""

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from .positioning_event_catalog import CatalogEntry
from .positioning_event_timing import timestamp, timing_fields

COVERAGE_PATH = Path(__file__).resolve().parents[4] / "packs/events/coverage.v1.yaml"


def load_coverage_manifest(path: Path = COVERAGE_PATH) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ValueError("event_coverage_manifest_invalid") from error
    if not isinstance(value, dict) or value.get("schema_version") != "event-coverage.v1":
        raise ValueError("event_coverage_manifest_invalid")
    return value


def _identity(row: dict[str, Any]) -> tuple[Any, ...]:
    timing = timing_fields(row)
    return (
        tuple(row.get(key) for key in ("event_key", "family", "phase"))
        + tuple(
            timing[key]
            for key in (
                "time_precision",
                "scheduled_at",
                "scheduled_date",
                "source_timezone",
                "jurisdiction",
                "window_start_at",
                "window_end_at",
                "scheduled_end_date",
            )
        )
        + (json.dumps(timing["timing_detail"], sort_keys=True),)
    )


def _required_event_gaps(
    catalog: list[CatalogEntry],
    events: list[dict[str, Any]],
    manifest: dict[str, Any],
    as_of: datetime,
) -> tuple[set[str], set[str], list[str]]:
    families = {row.family for row in catalog}
    visible = {
        _identity(row)
        for row in events
        if timestamp(row["known_at"]) <= as_of and row.get("source_url", "").startswith("https://")
    }
    missing, unregistered, reasons = set(), set(), []
    for row in manifest.get("required_events", []):
        if timestamp(row["known_at"]) > as_of:
            reasons.append("coverage_requirement_not_known_at_cutoff:" + row["event_key"])
            continue
        if row["family"] not in families:
            unregistered.add(row["family"])
        if _identity(row) not in visible:
            missing.add(row["event_key"])
    return missing, unregistered, reasons


def _unchecked_sources(manifest: dict[str, Any], as_of: datetime) -> set[str]:
    unchecked: set[str] = set()
    domains = manifest.get("review_domains", [])
    if not domains:
        unchecked.add("review_domains_missing")
    for domain in domains:
        if (
            domain.get("status") != "reviewed"
            or not domain.get("source_url", "").startswith("https://")
            or not domain.get("checked_at")
            or timestamp(domain["checked_at"]) > as_of
            or not domain.get("expires_at")
            or timestamp(domain["expires_at"]) < as_of
        ):
            unchecked.add(domain["domain"])
    window = manifest.get("review_window") or {}
    if (
        not window.get("start")
        or not window.get("end")
        or not (window["start"] <= as_of.date().isoformat() <= window["end"])
    ):
        unchecked.add("review_window_outside_cutoff")
    return unchecked


def _source_requirement_reason(row: Any, as_of: datetime) -> str:
    invalid = "coverage_source_requirement_invalid"
    if not isinstance(row, dict):
        return invalid
    if "known_at" in row:
        known = row["known_at"]
        if not isinstance(known, (str, datetime)):
            return invalid
        try:
            if timestamp(known) > as_of:
                return "coverage_source_requirement_not_known_at_cutoff"
        except ValueError:
            return invalid
    gap_id = row.get("gap_id")
    if (
        not isinstance(gap_id, str)
        or len(gap_id) > 200
        or not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*(?::[a-z0-9][a-z0-9_.-]*)*", gap_id)
    ):
        return invalid
    # A status label cannot discharge a requirement still in the unresolved list.
    return "coverage_source_requirement_unresolved:" + gap_id


def _unresolved_source_reasons(manifest: dict[str, Any], as_of: datetime) -> list[str]:
    rows = manifest.get("unresolved_source_requirements", [])
    if not isinstance(rows, list):
        return ["coverage_source_requirement_invalid"]
    return [_source_requirement_reason(row, as_of) for row in rows]


def audit_coverage(
    catalog: list[CatalogEntry],
    events: list[dict[str, Any]],
    manifest: dict[str, Any],
    as_of: datetime,
) -> dict[str, Any]:
    result: dict[str, Any] = dict(
        status="unavailable",
        manifest_as_of=None,
        review_window=None,
        missing_event_keys=[],
        unregistered_families=[],
        unreviewed_or_stale_sources=[],
        reasons=[],
    )
    if not manifest:
        return result | {"reasons": ["coverage_manifest_unavailable"]}
    known = manifest.get("known_at")
    if not known or timestamp(known) > as_of:
        return result | {"reasons": ["coverage_manifest_not_known_at_cutoff"]}
    if manifest.get("schema_version") != "event-coverage.v1":
        raise ValueError("event_coverage_manifest_invalid")
    result.update(manifest_as_of=known, review_window=manifest.get("review_window"))
    missing, unregistered, reasons = _required_event_gaps(catalog, events, manifest, as_of)
    unchecked = _unchecked_sources(manifest, as_of)
    reasons.extend(_unresolved_source_reasons(manifest, as_of))
    result.update(
        status="incomplete" if missing or unregistered or unchecked or reasons else "verified",
        missing_event_keys=sorted(missing),
        unregistered_families=sorted(unregistered),
        unreviewed_or_stale_sources=sorted(unchecked),
        reasons=sorted(set(reasons)),
    )
    return result
