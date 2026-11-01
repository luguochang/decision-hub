"""Prepare immutable material from saved receipts, then measure local T2 candles."""

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from bs4 import BeautifulSoup

from packages.kernel.decision_hub_kernel.application.positioning_event_catalog import load_catalog

from .calendar import parse_bea, parse_bls, parse_extra, parse_fed
from .measurement import measure_events


def _http_originals(
    raw: Path, known_at: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    events, sources = [], []
    for path in sorted(raw.glob("*.json")):
        receipt = json.loads(path.read_text(encoding="utf-8"))
        sources.append(receipt)
        if receipt.get("status") != 200:
            continue
        body = Path(receipt["path"]).read_bytes()
        if hashlib.sha256(body).hexdigest() != receipt["sha256"]:
            raise ValueError("official_original_changed")
        text = body.decode("utf-8-sig", errors="replace")
        url = receipt["url"]
        parsed = []
        if url.endswith("fomccalendars.htm"):
            parsed = parse_fed(text, url, known_at)
        elif "bea.gov/news/schedule" in url and "?" not in url:
            header = BeautifulSoup(text, "html.parser").select_one("th")
            match = re.search(r"Year (20\d{2})", header.get_text() if header else "")
            if match:
                parsed = parse_bea(text, int(match[1]), url, known_at)
        elif "treasury.gov/" in url:
            parsed = parse_extra(text, "treasury", url, known_at)
        for row in parsed:
            row["source_sha256"] = receipt["sha256"]
        events.extend(parsed)
    return events, sources


def parse_originals(
    raw: Path, known_at: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    events, sources = _http_originals(raw, known_at)
    for path in sorted(raw.glob("bls-*.web.txt")):
        body = path.read_bytes()
        year = int(path.name.split("-")[1].split(".")[0])
        url = f"https://www.bls.gov/schedule/{year}/home.htm"
        digest = hashlib.sha256(body).hexdigest()
        receipt = dict(
            url=url,
            path=str(path),
            sha256=digest,
            fetched_at=known_at.isoformat(),
            transport="web_official_extracted_text",
            bytes=len(body),
        )
        sources.append(receipt)
        parsed = parse_bls(body.decode("utf-8"), year, url, known_at)
        events.extend(row | {"source_sha256": digest} for row in parsed)
    for kind in ("retail", "nvidia"):
        path = raw / f"{kind}.web.txt"
        if path.is_file():
            body = path.read_bytes()
            text = body.decode("utf-8")
            url_match = re.search(r"\((https://[^\s)]+)\)", text)
            if not url_match:
                raise ValueError("extracted_official_source_url_missing")
            digest = hashlib.sha256(body).hexdigest()
            sources.append(
                dict(
                    url=url_match[1],
                    path=str(path),
                    sha256=digest,
                    fetched_at=known_at.isoformat(),
                    transport="web_official_extracted_text",
                    bytes=len(body),
                )
            )
            events.extend(
                row | {"source_sha256": digest}
                for row in parse_extra(text, kind, url_match[1], known_at)
            )
    unique = {e["event_key"]: e for e in events}
    return sorted(unique.values(), key=lambda e: e["scheduled_at"]), sources


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--prices", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("frozen_material_exists")
    now = datetime.now(UTC)
    events, sources = parse_originals(args.raw, now)
    # Two phases of one meeting share an eight-hour window; do not count twice.
    measured = measure_events(
        [e for e in events if e.get("phase") != "press_conference"], args.prices, now
    )
    coverage = {
        r.family: dict(status="official_schedule_unavailable", used=0) for r in load_catalog()
    }
    for family, value in measured.items():
        value["known_at"] = now.isoformat()
        value["coverage"]["phase_policy"] = "announcement_only_for_fomc_family_statistics"
        coverage[family] = value["coverage"]
    material = dict(
        schema_version="positioning-event-material.v1",
        known_at=now.isoformat(),
        events=events,
        measurements=measured,
        source_receipts=sources,
        coverage=coverage,
        surprise_history=[],
        limitations=[
            "No authenticated public surprise-history or consensus acquired.",
            "Contamination control covers only successfully parsed event families.",
            "Historical schedules acquired now are not historical PIT vintages.",
        ],
    )
    args.output.write_text(json.dumps(material, ensure_ascii=False, indent=2), encoding="utf-8")
    write_measured_index(args.output, measured, now)
    print(
        json.dumps(
            dict(
                events=Counter(e["family"] for e in events),
                measurements={
                    k: {
                        f: v[f]
                        for f in (
                            "sample_count",
                            "measured_vol_ratio",
                            "measured_grade",
                            "coverage",
                        )
                    }
                    for k, v in measured.items()
                },
            ),
            ensure_ascii=False,
            indent=2,
        )
    )


def write_measured_index(output: Path, measured: dict[str, Any], known_at: datetime) -> None:
    rows = []
    for entry in load_catalog():
        fields = measured.get(entry.family, {})
        rows.append(
            dict(
                family=entry.family,
                requested_grade=entry.requested_grade,
                **{
                    k: fields.get(k)
                    for k in (
                        "measured_grade",
                        "measured_vol_ratio",
                        "sample_count",
                        "average_btc_impact",
                        "coverage",
                    )
                },
            )
        )
    value = dict(
        schema_version="event-measurements.v1",
        known_at=known_at.isoformat(),
        material_path=str(output),
        catalog=rows,
    )
    output.with_name("catalog.measured.yaml").write_text(
        yaml.safe_dump(value, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
