"""Append calendar evidence into a fresh material; never rewrite earlier studies."""

import argparse
import hashlib
import io
import json
import re
from collections import Counter
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from packages.kernel.decision_hub_kernel.application.positioning_event_cards import timestamp
from packages.kernel.decision_hub_kernel.application.positioning_event_catalog import load_catalog
from packages.kernel.decision_hub_kernel.application.positioning_event_timing import (
    calendar_sort_key,
)

from .calendar_extensions import (
    derive_quarterly_expiries,
    parse_boj,
    parse_claims,
    parse_ecb,
    parse_fed_speeches,
    parse_ism,
    parse_michigan,
    parse_michigan_planned,
    parse_public_consensus,
)
from .freeze import write_measured_index
from .measurement import measure_events


def append_calendar_material(
    base: dict[str, Any], events: list[dict[str, Any]], receipts: list[dict[str, Any]],
    known_at: datetime,
) -> dict[str, Any]:
    """Add source-backed dates without recalculating prior studies or changing their clocks."""
    value = deepcopy(base)
    indexed = {row["event_key"]: row for row in value.get("events", [])}
    for row in events:
        if row["event_key"] in indexed and row != indexed[row["event_key"]]:
            raise ValueError("calendar_append_would_replace_event")
        if timestamp(row["known_at"]) > timestamp(known_at):
            raise ValueError("calendar_append_future_knowledge")
        indexed[row["event_key"]] = deepcopy(row)
    value.update(events=sorted(indexed.values(), key=calendar_sort_key),
                 known_at=known_at.isoformat())
    value["source_receipts"] = value.get("source_receipts", []) + deepcopy(receipts)
    value["limitations"] = value.get("limitations", []) + [
        "Election dates and observation windows added without historical price measurement.",
        "Newly acquired schedules are not historical point-in-time predictions."]
    return value


def _dispatch(body: bytes, url: str, known: datetime) -> list[dict[str, Any]]:
    if body.startswith(b"%PDF"):
        text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(body)).pages)
        return parse_michigan_planned(text, url, known) if "sca.isr.umich.edu" in url else []
    text = body.decode("utf-8-sig", errors="replace")
    if "ismworld.org" in url:
        return parse_ism(text, url, known)
    if "support.deribit.com" in url:
        return derive_quarterly_expiries(text, url, known)
    if "sca.isr.umich.edu" in url:
        return parse_michigan(text, url, known)
    if "federalreserve.gov" in url:
        return parse_fed_speeches(text, url, known)
    if "ecb.europa.eu/press/calendars/" in url:
        return parse_ecb(text, url, known)
    if "boj.or.jp/about/calendar/" in url:
        return parse_boj(text, url, known)
    if "dol.gov" in url:
        return parse_claims(text, url, known)
    return []


def read_supplement(
    raw: Path, known: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    events, receipts = [], []
    for path in sorted(raw.glob("*.json")):
        receipt = json.loads(path.read_text(encoding="utf-8"))
        receipts.append(receipt)
        if receipt.get("status") != 200:
            continue
        body = Path(receipt["path"]).read_bytes()
        if hashlib.sha256(body).hexdigest() != receipt["sha256"]:
            raise ValueError("official_supplement_original_changed")
        events.extend(
            row | {"source_sha256": receipt["sha256"]}
            for row in _dispatch(body, receipt["url"], known)
        )
    for path in sorted(raw.glob("*.web.txt")):
        body = path.read_bytes()
        url = re.search(r'(https://[^\s)"\}]+)', body.decode("utf-8"))
        if not url:
            continue
        digest = hashlib.sha256(body).hexdigest()
        receipts.append(
            dict(
                url=url[1],
                path=str(path),
                sha256=digest,
                bytes=len(body),
                fetched_at=datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(),
                transport="web_official_extracted_text"
                if "investing.com" not in url[1]
                else "web_public_calendar_extracted_text",
            )
        )
        events.extend(row | {"source_sha256": digest} for row in _dispatch(body, url[1], known))
    unique = {}
    for row in events:
        prior = unique.get(row["event_key"])
        if (
            prior
            and prior.get("measurement_eligible", True)
            and not row.get("measurement_eligible", True)
        ):
            continue
        unique[row["event_key"]] = row
    return list(unique.values()), receipts


def bind_consensus(events: list[dict[str, Any]], raw: Path, known: datetime) -> None:
    path = raw / "consensus-ism.web.txt"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    url = "https://www.investing.com/economic-calendar/ism-manufacturing-pmi-173"
    consensus = parse_public_consensus(text, url, known)
    for event in events:
        if (
            event["family"] == "ism_manufacturing"
            and consensus
            and event["scheduled_at"][:10] == consensus["scheduled_date"]
        ):
            event["consensus"] = {
                key: value for key, value in consensus.items() if key != "scheduled_date"
            } | {"source_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def build_material(
    base: dict[str, Any], raw: Path, prices: Path, known: datetime
) -> dict[str, Any]:
    extra, receipts = read_supplement(raw, known)
    indexed = {event["event_key"]: dict(event) for event in base["events"]}
    indexed.update({event["event_key"]: event for event in extra})
    events = sorted(indexed.values(), key=lambda row: row["scheduled_at"])
    bind_consensus(events, raw, known)
    eligible = [
        row
        for row in events
        if row.get("phase") != "press_conference" and row.get("measurement_eligible", True)
    ]
    measured = measure_events(eligible, prices, known)
    for family, value in measured.items():
        value["known_at"] = known.isoformat()
        excluded = sum(
            row["family"] == family and not row.get("measurement_eligible", True) for row in events
        )
        if excluded:
            value["coverage"]["excluded"]["planned_calendar_unverified_actual"] = excluded
        value["coverage"]["phase_policy"] = "decision_only_for_same_meeting_statistics"
    coverage = {
        entry.family: measured.get(entry.family, {}).get(
            "coverage", {"status": "official_exact_release_time_unavailable", "used": 0}
        )
        for entry in load_catalog()
    }
    return dict(
        schema_version=base["schema_version"],
        known_at=known.isoformat(),
        events=events,
        measurements=measured,
        coverage=coverage,
        source_receipts=base["source_receipts"] + receipts,
        surprise_history=base.get("surprise_history", []),
        limitations=base.get("limitations", [])
        + [
            "Added calendar families change contamination exclusions and RV estimates.",
            "Deribit expiries are explicitly rule-derived, not individual announcements.",
            "BOJ exact decision time unavailable; only confirmed press conference is timed.",
            "Michigan old planned calendar is excluded from realized historical measurement.",
            "No authenticated target-bound historical surprise samples acquired.",
        ],
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-material", type=Path, required=True)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--prices", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("supplement_material_already_exists")
    raw = args.base_material.read_bytes()
    before = hashlib.sha256(raw).hexdigest()
    value = build_material(json.loads(raw), args.raw, args.prices, datetime.now(UTC))
    value["base_material_sha256"] = before
    value["base_material_path"] = str(args.base_material)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    write_measured_index(args.output, value["measurements"], timestamp(value["known_at"]))
    if hashlib.sha256(args.base_material.read_bytes()).hexdigest() != before:
        raise ValueError("base_material_changed")
    print(
        json.dumps(
            dict(
                events=Counter(row["family"] for row in value["events"]),
                samples={key: row["sample_count"] for key, row in value["measurements"].items()},
                base_unchanged=True,
                output_sha256=hashlib.sha256(args.output.read_bytes()).hexdigest(),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
