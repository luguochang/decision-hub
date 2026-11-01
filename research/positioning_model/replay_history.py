"""Read-only, SHA-verified archive inventory shared across replay windows."""

from __future__ import annotations

import csv
import hashlib
import heapq
import io
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from packages.kernel.decision_hub_kernel.application.positioning_features import rows_from_history


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Archive:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.manifests: dict[str, Any] = {}
        self.cache: dict[str, bytes] = {}
        self.audit: dict[str, Any] = {}

    def manifest(self, symbol: str) -> dict[str, Any]:
        if symbol not in self.manifests:
            path = self.root / symbol / "manifest.json"
            self.manifests[symbol] = json.loads(path.read_text(encoding="utf-8"))
            self.audit[str(path)] = {"sha256": sha(path), "kind": "manifest"}
        return self.manifests[symbol]

    def records(self, symbol: str, dataset: str, start: str, end: str):
        files = self.manifest(symbol)["datasets"][dataset]["files"]
        for day, entry in sorted(files.items()):
            if not start <= day < end:
                continue
            path = self.root / symbol / entry["filename"]
            key = str(path)
            if key not in self.cache:
                raw = path.read_bytes()
                if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
                    raise ValueError("replay_raw_sha256_mismatch:" + key)
                self.cache[key] = raw
                self.audit[key] = {
                    "sha256": entry["sha256"],
                    "rows": entry["row_count"],
                    "coverage_status": entry.get("coverage_status"),
                    "parses": 0,
                }
            rows = list(csv.DictReader(io.StringIO(self.cache[key].decode("utf-8-sig"))))
            if len(rows) != entry["row_count"]:
                raise ValueError("replay_raw_row_count_mismatch:" + key)
            self.audit[key]["parses"] += 1
            yield from rows

    def features(self, symbol: str, start: datetime, end: datetime):
        def stream(dataset: str):
            for row in self.records(
                symbol,
                dataset,
                (start - timedelta(days=93)).date().isoformat(),
                (end + timedelta(days=1)).date().isoformat(),
            ):
                yield from rows_from_history(row, dataset)

        sources = [stream(name) for name in ("metrics", "funding", "klines_1h", "dvol")]
        return heapq.merge(*sources, key=lambda row: row.visible_at)

    def prices(self, symbol: str, dataset: str, start: datetime, end: datetime):
        return {
            datetime.fromisoformat(row["period_end"]): tuple(
                float(row[key]) for key in ("open", "high", "low", "close")
            )
            for row in self.records(
                symbol,
                dataset,
                (start - timedelta(days=1)).date().isoformat(),
                (end + timedelta(days=1)).date().isoformat(),
            )
            if start <= datetime.fromisoformat(row["period_end"]) <= end
        }
