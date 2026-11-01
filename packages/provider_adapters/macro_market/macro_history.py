"""FRED CSV history with configuration-derived publication clocks."""

import calendar
import csv
import hashlib
import io
import json
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import yaml

from packages.kernel.decision_hub_kernel.application.macro_liquidity import MacroObservation

RULES_PATH = Path(__file__).resolve().parents[3] / "packs/positioning/macro_release_rules.v1.yaml"
DEFAULT_DATA_ROOT = Path("D:/DH-positioning-data/macro")


def load_release_rules() -> dict[str, Any]:
    return yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))


def _holidays(year: int, config: dict[str, Any]) -> set[date]:
    days: set[date] = set()
    for near in (year - 1, year, year + 1):
        for value in config["fixed"]:
            day = date.fromisoformat(f"{near}-{value}")
            days.add(day + timedelta(days={5: -1, 6: 1}.get(day.weekday(), 0)))
        for month, weekday, nth in config["nth_weekday"]:
            last_day = calendar.monthrange(near, month)[1]
            candidates = [date(near, month, d) for d in range(1, last_day + 1)
                          if date(near, month, d).weekday() == weekday]
            days.add(candidates[nth - 1 if nth > 0 else nth])
    return days


def _business(day: date, config: dict[str, Any]) -> date:
    holidays = _holidays(day.year, config)
    while day.weekday() >= 5 or day in holidays:
        day += timedelta(days=1)
    return day


def available_at(series: str, period: date, rules: dict[str, Any]) -> datetime:
    rule = rules["rules"][rules["series"][series]["rule"]]
    if rule["mode"] == "weekly":
        day = period + timedelta(days=(rule["weekday"] - period.weekday()) % 7)
    elif rule["mode"] == "next_business_day":
        day = period + timedelta(days=1)
    else:
        raise ValueError("macro_release_mode_invalid")
    day = _business(day, rules["calendar"])
    return datetime.combine(day, time.fromisoformat(rule["time"]),
                            ZoneInfo(rule["timezone"])).astimezone(UTC)


def _csv_rows(series: str, payload: str, rules: dict[str, Any]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for row in csv.DictReader(io.StringIO(payload)):
        period = date.fromisoformat(row.get("observation_date") or row["DATE"])
        if period < date(2022, 1, 1):
            continue
        value = row[series]
        if value not in ("", ".") and not Decimal(value).is_finite():
            raise ValueError("macro_nonfinite_value")
        rows.append(dict(observation_date=period.isoformat(), value=value if value != "." else "",
                         available_at=available_at(series, period, rules).isoformat()))
    if not rows:
        raise ValueError("macro_history_empty")
    if len({row["observation_date"] for row in rows}) != len(rows):
        raise ValueError("macro_history_duplicate_date")
    return sorted(rows, key=lambda row: row["observation_date"])


async def _download_series(
    root: Path, series: str, client: httpx.AsyncClient, rules: dict[str, Any],
) -> dict[str, Any]:
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}&cosd=2022-01-01"
    downloaded = datetime.now(UTC).isoformat()
    try:
        response = await client.get(url)
        response.raise_for_status()
        rows = _csv_rows(series, response.text, rules)
        raw = root / "raw" / f"{series}.csv"
        raw.write_bytes(response.content)
        output = root / f"{series}.csv"
        with output.open("w", encoding="utf-8", newline="") as stream:
            fields = ["observation_date", "value", "available_at"]
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        return dict(status="ok", url=url, downloaded_at=downloaded,
                    sha256=hashlib.sha256(output.read_bytes()).hexdigest(),
                    raw_sha256=hashlib.sha256(response.content).hexdigest(),
                    row_count=len(rows), missing_count=sum(not row["value"] for row in rows),
                    first_date=rows[0]["observation_date"], last_date=rows[-1]["observation_date"],
                    source_unit=rules["series"][series]["source_unit"])
    except (httpx.HTTPError, ValueError, KeyError, InvalidOperation) as exc:
        return dict(status="failed", url=url, downloaded_at=downloaded, error=str(exc))


async def download_macro_history(
    root: Path, *, client: httpx.AsyncClient, series_ids: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    rules = load_release_rules()
    root.mkdir(parents=True, exist_ok=True)
    (root / "raw").mkdir(exist_ok=True)
    series_ids = series_ids or tuple(rules["series"])
    if (root / "manifest.json").exists() or any(
        (root / f"{series}.csv").exists() for series in series_ids
    ):
        raise FileExistsError("macro_history_preserve_existing")
    manifest: dict[str, Any] = dict(schema_version="macro-history.v1", series={},
        rules_sha256=hashlib.sha256(RULES_PATH.read_bytes()).hexdigest(),
        timing_basis=rules["timing_basis"], vintage_status=rules["vintage_status"],
        limitations=rules["limitations"])
    for series in series_ids:
        manifest["series"][series] = await _download_series(root, series, client, rules)
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False),
                                            encoding="utf-8")
    return manifest


def _snapshot_rows(
    root: Path, series: str, item: dict[str, Any], rules: dict[str, Any],
) -> list[MacroObservation]:
    if item["status"] != "ok":
        raise ValueError(item.get("error", "macro_download_failed"))
    if item["source_unit"] != rules["series"][series]["source_unit"]:
        raise ValueError("macro_history_unit_mismatch")
    payload = (root / f"{series}.csv").read_bytes()
    raw = (root / "raw" / f"{series}.csv").read_bytes()
    if (hashlib.sha256(payload).hexdigest() != item["sha256"]
            or hashlib.sha256(raw).hexdigest() != item["raw_sha256"]):
        raise ValueError("macro_history_hash_mismatch")
    rows: list[MacroObservation] = []
    for row in csv.DictReader(io.StringIO(payload.decode("utf-8"))):
        period = date.fromisoformat(row["observation_date"])
        release = datetime.fromisoformat(row["available_at"])
        if release != available_at(series, period, rules) or period < date(2022, 1, 1):
            raise ValueError("macro_history_release_mismatch")
        value = Decimal(row["value"]) if row["value"] else None
        if value is not None and not value.is_finite():
            raise ValueError("macro_nonfinite_value")
        rows.append(MacroObservation(period, release, value))
    if (len(rows) != item["row_count"] or len({r.observation_date for r in rows}) != len(rows)
            or sum(r.value is None for r in rows) != item["missing_count"]):
        raise ValueError("macro_history_count_mismatch")
    return sorted(rows, key=lambda row: row.observation_date)


def read_macro_history(
    root: Path = DEFAULT_DATA_ROOT,
) -> tuple[dict[str, list[MacroObservation]], dict[str, str]]:
    history: dict[str, list[MacroObservation]] = {}
    gaps: dict[str, str] = {}
    rules = load_release_rules()
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        rules_hash = hashlib.sha256(RULES_PATH.read_bytes()).hexdigest()
        if (not isinstance(manifest, dict) or manifest.get("schema_version") != "macro-history.v1"
                or manifest.get("rules_sha256") != rules_hash
                or not isinstance(manifest.get("series"), dict)):
            raise ValueError("macro_history_manifest_invalid")
    except (OSError, ValueError, TypeError) as exc:
        return {}, {series: str(exc) for series in rules["series"]}
    for series in rules["series"]:
        try:
            history[series] = _snapshot_rows(root, series, manifest["series"][series], rules)
        except (OSError, ValueError, KeyError, TypeError, InvalidOperation) as exc:
            gaps[series] = str(exc)
    return history, gaps
