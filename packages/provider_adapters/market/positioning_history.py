"""Authenticated 92-day history and public incremental tails; Decimal prices at input."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
from collections.abc import Callable, Iterable
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from packages.kernel.decision_hub_kernel.application.positioning_features import (
    PositioningRow,
    rows_from_history,
)
from packages.provider_adapters.research.raw_capture import CapturingAsyncClient

_DATASETS = ("metrics", "klines_1h", "funding", "dvol")
_METRICS = {
    "oi_value": ("openInterestHist", "sumOpenInterestValue"),
    "global_ls_ratio": ("globalLongShortAccountRatio", "longShortRatio"),
    "top_ls_ratio": ("topLongShortPositionRatio", "longShortRatio"),
    "taker_ratio": ("takerlongshortRatio", "buySellRatio"),
}


def merge_rows(*groups: Iterable[PositioningRow]) -> list[PositioningRow]:
    values: dict[tuple[str, datetime, bool], PositioningRow] = {}
    for group in groups:
        for row in group:
            key = (row.metric, row.period_end, row.reference)
            prior = values.get(key)
            # A later poll must not move an already observed period behind newer bars.
            if prior is None or row.visible_at < prior.visible_at:
                values[key] = row
    return sorted(values.values(), key=lambda row: (row.visible_at, row.period_end, row.metric))


class HistoryWindow:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.manifests: dict[str, dict[str, Any]] = {}
        self.audit: dict[str, dict[str, Any]] = {}
        self.cache: dict[tuple[str, str], tuple[PositioningRow, ...]] = {}

    def _manifest(self, symbol: str) -> dict[str, Any]:
        if symbol not in self.manifests:
            raw = (self.root / symbol / "manifest.json").read_bytes()
            body = json.loads(raw)
            if body["schema"] != "positioning-history.v1" or body["symbol"] != symbol:
                raise ValueError("positioning_history_manifest_invalid")
            self.manifests[symbol] = body
            self.audit[symbol] = dict(manifest_sha256=hashlib.sha256(raw).hexdigest(), files={})
        return self.manifests[symbol]

    def _read(self, symbol: str, dataset: str, entry: dict[str, Any]) -> tuple[PositioningRow, ...]:
        base = (self.root / symbol).resolve()
        path = (base / entry["filename"]).resolve()
        if not path.is_relative_to(base):
            raise ValueError("positioning_history_path_invalid")
        key = (symbol, entry["filename"])
        if key not in self.cache:
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
                raise ValueError("positioning_history_sha256_mismatch")
            records = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
            if len(records) != entry["row_count"]:
                raise ValueError("positioning_history_row_count_mismatch")
            self.cache[key] = tuple(
                row for record in records for row in rows_from_history(record, dataset)
            )
            self.audit[symbol]["files"][entry["filename"]] = dict(
                sha256=entry["sha256"],
                row_count=len(records),
                coverage_status=entry.get("coverage_status"),
                missing_period_ends=entry.get("missing_period_ends", []),
            )
        return self.cache[key]

    def load(self, symbol: str, *, as_of: datetime) -> list[PositioningRow]:
        manifest = self._manifest(symbol)
        low = as_of - timedelta(days=92)
        rows = []
        for dataset in _DATASETS:
            for day, entry in sorted(
                manifest["datasets"].get(dataset, {}).get("files", {}).items()
            ):
                if low.strftime("%Y-%m-%d") <= day <= as_of.strftime("%Y-%m-%d"):
                    rows.extend(
                        row
                        for row in self._read(symbol, dataset, entry)
                        if low <= row.period_end <= as_of
                    )
        return merge_rows(rows)

    def proof(self, symbol: str) -> dict[str, Any]:
        return self.audit.get(symbol, {})


def _ms(value: int | str) -> datetime:
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(value))


def _encode(row: PositioningRow) -> dict[str, Any]:
    return {
        key: value.isoformat()
        if isinstance(value, datetime)
        else str(value)
        if isinstance(value, Decimal)
        else value
        for key, value in asdict(row).items()
    }


def _decode(row: dict[str, Any]) -> PositioningRow:
    return PositioningRow(
        datetime.fromisoformat(row["period_end"]),
        row["metric"],
        Decimal(row["value"]) if row["value"] is not None else None,
        row["cadence_seconds"],
        datetime.fromisoformat(row["available_at"]) if row["available_at"] else None,
        row["reference"],
    )


class PublicTail:
    def __init__(
        self,
        root: Path,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        proxy: str | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.root, self.transport, self.proxy = root, transport, proxy
        self.clock = clock or (lambda: datetime.now(UTC))
        self.cache: dict[str, list[PositioningRow]] = {}
        self.digests: dict[str, str] = {}

    def _load(self, symbol: str) -> list[PositioningRow]:
        if symbol not in self.cache:
            pointer = self.root / symbol / "latest.json"
            rows = []
            if pointer.exists():
                meta = json.loads(pointer.read_text(encoding="utf-8"))
                if Path(meta["file"]).name != meta["file"]:
                    raise ValueError("positioning_tail_path_invalid")
                raw = (pointer.parent / meta["file"]).read_bytes()
                digest = hashlib.sha256(raw).hexdigest()
                if digest != meta["sha256"]:
                    raise ValueError("positioning_tail_sha256_mismatch")
                rows = [_decode(row) for row in json.loads(raw)]
                self.digests[symbol] = digest
            self.cache[symbol] = rows
        return self.cache[symbol]

    def _save(self, symbol: str, rows: list[PositioningRow]) -> None:
        raw = json.dumps(
            [_encode(row) for row in rows], sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
        digest = hashlib.sha256(raw).hexdigest()
        folder = self.root / symbol
        folder.mkdir(parents=True, exist_ok=True)
        name = digest + ".json"
        target = folder / name
        if target.exists() and target.read_bytes() != raw:
            raise ValueError("positioning_tail_content_conflict")
        if not target.exists():
            target.write_bytes(raw)
        temporary = folder / ".latest.tmp"
        temporary.write_text(json.dumps(dict(file=name, sha256=digest)), encoding="utf-8")
        os.replace(temporary, folder / "latest.json")
        self.cache[symbol], self.digests[symbol] = rows, digest

    @staticmethod
    def _start(metric: str, history: list[PositioningRow], now: datetime) -> datetime:
        ends = [row.period_end for row in history if row.metric == metric and row.reference]
        last = max(ends) if ends else now - timedelta(hours=25 if metric == "minute_close" else 48)
        return last + timedelta(milliseconds=1) if metric == "funding_rate" else last

    async def update(
        self, symbol: str, history: list[PositioningRow], *, as_of: datetime
    ) -> tuple[list[PositioningRow], list[str]]:
        cached = self._load(symbol)
        existing = merge_rows(history, cached)
        added, gaps = [], []
        metrics = (*_METRICS, "close", "funding_rate", "dvol", "minute_close")
        async with CapturingAsyncClient(
            timeout=10, trust_env=False, proxy=self.proxy, transport=self.transport
        ) as client:
            for metric in metrics:
                start = self._start(metric, existing, as_of)
                if metric in _METRICS and metric != "taker_ratio":
                    start += timedelta(minutes=5)
                elif metric == "dvol":
                    start -= timedelta(hours=1)
                if start < as_of - timedelta(days=29):
                    gaps.append("positioning_tail_too_old:" + metric)
                    continue
                try:
                    added.extend(await self._fetch(client, symbol, metric, start, as_of))
                except (
                    httpx.HTTPError,
                    ValueError,
                    TypeError,
                    KeyError,
                    IndexError,
                    ArithmeticError,
                ) as error:
                    gaps.append("positioning_tail_failed:" + metric + ":" + type(error).__name__)
        low = as_of - timedelta(days=92)
        rows = merge_rows(cached, added)
        rows = [
            row
            for row in rows
            if row.period_end >= low
            and (row.metric != "minute_close" or row.period_end >= as_of - timedelta(hours=26))
        ]
        self._save(symbol, rows)
        combined = merge_rows(history, rows)
        for metric in metrics:
            ends = [row.period_end for row in combined if row.metric == metric]
            cadence = (
                300
                if metric in _METRICS
                else 60
                if metric == "minute_close"
                else (28800 if metric == "funding_rate" else 3600)
            )
            if not ends or (as_of - max(ends)).total_seconds() > cadence + 5:
                gaps.append("positioning_tail_missing:" + metric)
        return rows, gaps

    async def _fetch(
        self, client: CapturingAsyncClient, symbol: str, metric: str, start: datetime, end: datetime
    ) -> list[PositioningRow]:
        cadence = (
            300
            if metric in _METRICS
            else 60
            if metric == "minute_close"
            else (28800 if metric == "funding_rate" else 3600)
        )
        if (
            metric in {"close", "minute_close"}
            and start + timedelta(seconds=cadence) > end
            or metric in _METRICS
            and start > end
        ):
            return []
        rows = []
        while start <= end:
            limit = min(500, max(1, math.ceil((end - start).total_seconds() / cadence) + 1))
            url = self._url(symbol, metric, start, end, limit)
            response = await client.get(url)
            response.raise_for_status()
            payload = response.json()
            raw = payload["result"]["data"] if metric == "dvol" else payload
            if not isinstance(raw, list):
                raise ValueError("positioning_tail_payload_invalid")
            observed = self.clock()
            parsed = [self._row(metric, record, observed) for record in raw]
            rows.extend(row for row in parsed if row.period_end <= end)
            if len(raw) < limit or not parsed or metric == "dvol":
                break
            latest = max(row.period_end for row in parsed)
            following = (
                latest
                if metric in {"close", "minute_close"}
                else (
                    latest
                    if metric == "taker_ratio"
                    else latest + timedelta(seconds=cadence)
                    if metric in _METRICS
                    else latest + timedelta(milliseconds=1)
                )
            )
            if following <= start or latest > end:
                break
            start = following
        return rows

    @staticmethod
    def _url(symbol: str, metric: str, start: datetime, end: datetime, limit: int) -> str:
        begin, finish = int(start.timestamp() * 1000), int(end.timestamp() * 1000)
        if metric == "dvol":
            return "https://www.deribit.com/api/v2/public/get_volatility_index_data?" + urlencode(
                dict(
                    currency=symbol.removesuffix("USDT"),
                    start_timestamp=begin,
                    end_timestamp=finish,
                    resolution="3600",
                )
            )
        params: dict[str, Any] = dict(symbol=symbol, startTime=begin, endTime=finish, limit=limit)
        if metric in _METRICS:
            params["period"] = "5m"
            path = "futures/data/" + _METRICS[metric][0]
        elif metric == "funding_rate":
            path = "fapi/v1/fundingRate"
        else:
            path = "fapi/v1/klines"
            params["interval"] = "1m" if metric == "minute_close" else "1h"
        return "https://fapi.binance.com/" + path + "?" + urlencode(params)

    @staticmethod
    def _row(metric: str, record: Any, observed: datetime) -> PositioningRow:
        if metric in _METRICS:
            end, value, cadence = _ms(record["timestamp"]), record[_METRICS[metric][1]], 300
            if metric == "taker_ratio":
                end += timedelta(minutes=5)
        elif metric == "funding_rate":
            end, value, cadence = _ms(record["fundingTime"]), record["fundingRate"], 28800
        else:
            cadence = 60 if metric == "minute_close" else 3600
            end, value = _ms(record[0]) + timedelta(seconds=cadence), record[4]
        return PositioningRow(end, metric, Decimal(str(value)), cadence, observed)
