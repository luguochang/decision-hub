"""Post-hoc window selection only; no feature, probability or gate fitting."""

from __future__ import annotations

import json
import pickle
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .replay_history import sha

SYMBOLS = ("BTCUSDT", "ETHUSDT")
START = datetime(2024, 1, 1, tzinfo=UTC)
END = datetime(2026, 11, 1, tzinfo=UTC)


def _spaced(entries: list[dict[str, Any]], count: int = 2) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for entry in entries:
        t = datetime.fromisoformat(entry["as_of"])
        if all(
            abs((t - datetime.fromisoformat(row["as_of"])).total_seconds()) >= 604800
            for row in selected
        ):
            selected.append(entry)
        if len(selected) == count:
            break
    return selected


def squeeze_windows(t4: Path) -> dict[str, Any]:
    lock = json.loads((t4 / "selection-lock.json").read_text(encoding="utf-8"))
    path = t4 / "development.pkl"
    if sha(path) != lock["development_pickle_sha256"]:
        raise ValueError("replay_t4_dataset_sha256_mismatch")
    # This locally generated, authenticated dataset is never loaded by product code.
    with path.open("rb") as stream:
        rows = pickle.load(stream)["rows"]
    ranked = sorted(
        (
            {
                "symbol": r.symbol,
                "as_of": r.as_of.isoformat(),
                "return24": r.return24,
                "short_crowding": r.short,
            }
            for r in rows
            if START <= r.as_of < END and r.state == "B" and r.return24 is not None
        ),
        key=lambda r: (-r["return24"], r["as_of"], r["symbol"]),
    )
    return {
        "eligible": len(ranked),
        "ranked": ranked,
        "selected": _spaced(ranked),
        "dataset_sha256": sha(path),
        "selection_only": True,
        "october_note": "T4 final state B count equals development B; no October B omitted",
    }


def _quiet_day(bars: dict[datetime, tuple[float, ...]], start: datetime):
    strict, close = True, True
    for i in range(42):
        t = start + timedelta(hours=4 * i)
        path = [bars.get(t + timedelta(hours=j)) for j in range(5)]
        if any(row is None for row in path):
            return False, False, False
        values = [row for row in path if row is not None]
        first = values[0][3]
        close &= abs(values[-1][3] / first - 1) < 0.015
        strict &= (
            max(row[1] for row in values[1:]) - min(row[2] for row in values[1:])
        ) / first < 0.015
    return strict and close, close, True


def quiet_windows(bars: dict[str, Any], start: datetime, end: datetime) -> dict[str, Any]:
    strict, close, unknown = [], [], []
    current, examined = start, 0
    while current + timedelta(days=7) <= end:
        verdicts = [_quiet_day(bars[symbol], current) for symbol in SYMBOLS]
        entry = {"as_of": current.isoformat(), "both_assets": True}
        if not all(v[2] for v in verdicts):
            unknown.append(current.isoformat())
        if all(v[0] for v in verdicts):
            strict.append(entry)
        if all(v[1] for v in verdicts):
            close.append(entry)
        current += timedelta(days=1)
        examined += 1
    return {
        "examined_daily_starts": examined,
        "coverage_complete_count": examined - len(unknown),
        "coverage_unknown_starts": unknown,
        "strict_count": len(strict),
        "close_only_count": len(close),
        "strict_selected": _spaced(strict),
        "close_only_selected": _spaced(close),
        "strict_starts": strict,
        "close_only_starts": close,
        "definition": "42 complete4h path ranges <1.5%, both assets",
    }


def select_windows(archive: Any, t4: Path):
    squeeze = squeeze_windows(t4)
    bars = {symbol: archive.prices(symbol, "klines_1h", START, END) for symbol in SYMBOLS}
    quiet = quiet_windows(bars, START, END)
    windows: list[dict[str, Any]] = [
        {
            "id": "2026-crash",
            "start": "2026-10-12T00:00:00+00:00",
            "end": "2026-11-01T00:00:00+00:00",
            "selection": "fixed",
        },
        {
            "id": "2025-liquidation",
            "start": "2025-10-05T00:00:00+00:00",
            "end": "2025-10-16T00:00:00+00:00",
            "selection": "fixed",
        },
    ]
    for i in range(2):
        entry = squeeze["selected"][i] if i < len(squeeze["selected"]) else None
        windows.append(_window("squeeze-" + str(i + 1), entry, -1, 2, "posthoc24hreturn"))
        strict = quiet["strict_selected"]
        entry = strict[i] if i < len(strict) else None
        candidate = quiet["close_only_selected"]
        fallback = candidate[i] if entry is None and i < len(candidate) else None
        window = _window(
            "quiet-" + str(i + 1),
            entry or fallback,
            0,
            7,
            "strict" if entry else "strict_unavailable_close_candidate_only",
        )
        window["strict_quiet_satisfied"] = entry is not None
        windows.append(window)
    return windows, {"squeeze": squeeze, "quiet": quiet}


def _window(
    name: str, entry: dict[str, Any] | None, before: int, after: int, method: str
) -> dict[str, Any]:
    t = datetime.fromisoformat(entry["as_of"]) if entry else None
    return {
        "id": name,
        "start": (t + timedelta(days=before)).isoformat() if t else None,
        "end": (t + timedelta(days=after)).isoformat() if t else None,
        "selection": method,
        "selected_record": entry,
    }
