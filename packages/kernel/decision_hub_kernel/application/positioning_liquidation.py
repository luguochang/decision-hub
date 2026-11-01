"""Durable, original-bound liquidation windows; complete hours never gain poll weight."""

from __future__ import annotations

import hashlib
import json
import math
import os
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from packages.kernel.decision_hub_kernel.ports.positioning import PositioningSnapshotV1
from packages.provider_adapters.research.raw_capture import RawBodyArchive

_SIDES = ("liq_long_1h", "liq_short_1h")
_SCHEMA = "positioning-liquidation.v1"


def _json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _hour(at: datetime) -> datetime:
    return at.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def _put(folder: Path, data: bytes, *, prefix: str = "") -> tuple[str, Path]:
    digest = hashlib.sha256(data).hexdigest()
    target = folder / (prefix + digest + ".json")
    folder.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.read_bytes() != data:
        raise ValueError("positioning_liquidation_immutable_content_conflict")
    if not target.exists():
        temporary = folder / ("." + uuid.uuid4().hex + ".tmp")
        temporary.write_bytes(data)
        os.replace(temporary, target)
    return digest, target


class PositioningLiquidationAccumulator:
    def __init__(self, root: Path, *, raw_archive: RawBodyArchive) -> None:
        self.root, self.raw_archive = root, raw_archive

    def _load(self, symbol: str) -> tuple[dict[str, Any], str | None]:
        pointer = self.root / symbol / "latest.json"
        if not pointer.exists():
            return dict(schema_version=_SCHEMA, symbol=symbol, hours={}), None
        meta = json.loads(pointer.read_bytes())
        if Path(meta["file"]).name != meta["file"] or not meta["file"].startswith("state-"):
            raise ValueError("positioning_liquidation_state_path_invalid")
        raw = (pointer.parent / meta["file"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
            raise ValueError("positioning_liquidation_state_sha256_mismatch")
        state = json.loads(raw)
        if state["schema_version"] != _SCHEMA or state["symbol"] != symbol:
            raise ValueError("positioning_liquidation_state_identity_invalid")
        return state, meta["sha256"]

    def _save(self, symbol: str, state: dict[str, Any]) -> str:
        folder = self.root / symbol
        digest, target = _put(folder, _json(state), prefix="state-")
        temporary = folder / (".latest-" + uuid.uuid4().hex + ".tmp")
        temporary.write_bytes(_json(dict(file=target.name, sha256=digest)))
        os.replace(temporary, folder / "latest.json")
        return digest

    def _validate(
        self, symbol: str, rows: Sequence[PositioningSnapshotV1], as_of: datetime
    ) -> None:
        if symbol not in ("BTCUSDT", "ETHUSDT") or any(row.symbol != symbol for row in rows):
            raise ValueError("positioning_liquidation_symbol_invalid")
        if as_of.utcoffset() is None:
            raise ValueError("positioning_liquidation_timezone_required")
        names = [row.metric for row in rows]
        if len(set(names)) != len(names):
            raise ValueError("positioning_liquidation_duplicate_side")
        for row in rows:
            times = (row.fetched_at, row.period_end, row.coverage_start, row.coverage_end)
            if any(at is not None and at > as_of for at in times):
                raise ValueError("positioning_liquidation_future_source")
            if row.raw_sha256 is not None:
                self.raw_archive.read("raw://sha256/" + row.raw_sha256)

    @staticmethod
    def _observation(
        symbol: str, rows: Sequence[PositioningSnapshotV1], as_of: datetime
    ) -> dict[str, Any]:
        known_at = max((row.fetched_at for row in rows), default=as_of)
        sides = {row.metric: row for row in rows}
        complete = len(sides) == 2 and all(
            row.status == "ok"
            and row.value is not None
            and row.coverage_start is not None
            and row.coverage_end is not None
            and row.coverage_start <= row.fetched_at - timedelta(hours=1)
            and row.coverage_end >= row.fetched_at
            for row in rows
        )
        if complete:
            a, b = (sides[side] for side in _SIDES)
            complete = (a.fetched_at, a.coverage_start, a.coverage_end) == (
                b.fetched_at,
                b.coverage_start,
                b.coverage_end,
            )
        status = "complete" if complete else "partial" if rows else "gap"
        return dict(
            schema_version=_SCHEMA,
            symbol=symbol,
            observed_at=known_at.isoformat(),
            hour=_hour(known_at).isoformat(),
            status=status,
            window_start=(known_at - timedelta(hours=1)).isoformat(),
            window_end=known_at.isoformat(),
            long=str(sides[_SIDES[0]].value)
            if _SIDES[0] in sides and sides[_SIDES[0]].value is not None
            else None,
            short=str(sides[_SIDES[1]].value)
            if _SIDES[1] in sides and sides[_SIDES[1]].value is not None
            else None,
            snapshots=[
                row.model_dump(mode="json") for row in sorted(rows, key=lambda row: row.metric)
            ],
        )

    def _read_observation(self, symbol: str, digest: str) -> dict[str, Any]:
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("positioning_liquidation_observation_identity_invalid")
        raw = (self.root / symbol / "observations" / (digest + ".json")).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("positioning_liquidation_observation_sha256_mismatch")
        value: dict[str, Any] = json.loads(raw)
        if value["symbol"] != symbol or value["schema_version"] != _SCHEMA:
            raise ValueError("positioning_liquidation_observation_identity_invalid")
        for row in value["snapshots"]:
            if row["raw_sha256"] is not None:
                self.raw_archive.read("raw://sha256/" + row["raw_sha256"])
        return value

    def _references(
        self,
        symbol: str,
        state: dict[str, Any],
        as_of: datetime,
        *,
        exclude: str | None = None,
        before: datetime | None = None,
    ) -> list[tuple[str, dict[str, Any]]]:
        low, high = as_of - timedelta(days=30), _hour(as_of)
        references = []
        for hour, record in sorted(state["hours"].items()):
            digest = record.get("reference_ref")
            if digest is None or digest == exclude:
                continue
            value = self._read_observation(symbol, digest)
            if (
                datetime.fromisoformat(value["window_start"]) >= low
                and datetime.fromisoformat(value["window_end"]) <= high
                and datetime.fromisoformat(hour) < high
                and datetime.fromisoformat(value["observed_at"]) <= as_of
                and (before is None or datetime.fromisoformat(value["window_end"]) <= before)
            ):
                references.append((digest, value))
        return references

    def _record(
        self,
        symbol: str,
        state: dict[str, Any],
        current: dict[str, Any],
        digest: str,
        as_of: datetime,
    ) -> str:
        before = _json(state)
        hour = current["hour"]
        record = state["hours"].setdefault(hour, dict(first_ref=digest))
        record.setdefault(current["status"] + "_ref", digest)
        if current["status"] == "complete" and "reference_ref" not in record:
            start, end = (
                datetime.fromisoformat(current[key]) for key in ("window_start", "window_end")
            )
            originals = [
                self._read_observation(symbol, row["reference_ref"])
                for row in state["hours"].values()
                if row.get("reference_ref")
            ]
            overlap = any(
                start < datetime.fromisoformat(row["window_end"])
                and end > datetime.fromisoformat(row["window_start"])
                for row in originals
            )
            if not overlap:
                record["reference_ref"] = digest
        low = _hour(as_of - timedelta(days=30)).isoformat()
        state["hours"] = {key: value for key, value in state["hours"].items() if key >= low}
        # Existing hourly decisions stay immutable; another poll cannot increase reference weight.
        if before != _json(state):
            state["updated_at"] = as_of.isoformat()
            return self._save(symbol, state)
        return ""

    def observe(
        self, symbol: str, snapshots: Sequence[PositioningSnapshotV1], *, as_of: datetime
    ) -> dict[str, Any]:
        if any(row.symbol != symbol for row in snapshots):
            raise ValueError("positioning_liquidation_symbol_invalid")
        rows = [row for row in snapshots if row.venue == "okx" and row.metric in _SIDES]
        self._validate(symbol, rows, as_of)
        state, old_digest = self._load(symbol)
        if state.get("updated_at") and datetime.fromisoformat(state["updated_at"]) > as_of:
            raise ValueError("positioning_liquidation_future_state")
        current = self._observation(symbol, rows, as_of)
        digest, path = _put(self.root / symbol / "observations", _json(current))
        state_digest = self._record(symbol, state, current, digest, as_of) or old_digest
        before = datetime.fromisoformat(current["window_start"]) if rows else None
        references = self._references(symbol, state, as_of, exclude=digest, before=before)
        return self._summary(state, current, references, as_of, state_digest, digest, path)

    @staticmethod
    def _summary(
        state: dict[str, Any],
        current: dict[str, Any],
        references: list[tuple[str, dict[str, Any]]],
        as_of: datetime,
        state_digest: str | None,
        digest: str,
        path: Path,
    ) -> dict[str, Any]:
        end = datetime.fromisoformat(current["window_end"])
        complete = current["status"] == "complete" and 0 <= (as_of - end).total_seconds() <= 900
        values = sorted(max(float(row["long"]), float(row["short"])) for _, row in references)
        percentile = values[math.ceil(0.99 * len(values)) - 1] if len(values) >= 168 else None
        percentile = percentile if percentile is not None and percentile > 0 else None
        hours = [
            datetime.fromisoformat(hour)
            for hour in state["hours"]
            if datetime.fromisoformat(hour) <= _hour(as_of)
        ]
        expected = int((_hour(as_of) - min(hours)).total_seconds() / 3600) + 1 if hours else 0
        gaps = []
        if not complete:
            gaps.append("positioning_liquidation_current_incomplete")
        if len(values) < 168:
            gaps.append("positioning_liquidation_reference_hours_insufficient")
        elif percentile is None:
            gaps.append("positioning_liquidation_reference_threshold_nonpositive")
        risk = dict(
            liquidation_complete=complete,
            liquidation_reference_hours=len(values),
            liquidation_long_1h=float(current["long"]) if current["long"] is not None else None,
            liquidation_short_1h=float(current["short"]) if current["short"] is not None else None,
            liquidation_percentile99=percentile,
        )
        reference = dict(
            schema_version=_SCHEMA,
            symbol=current["symbol"],
            as_of=as_of.isoformat(),
            status="ready" if complete and percentile is not None else "unknown",
            observed_hours=len(hours),
            partial_hours=sum("partial_ref" in row for row in state["hours"].values()),
            gap_hours=expected
            - sum("complete_ref" in row or "partial_ref" in row for row in state["hours"].values()),
            reference_hours=len(values),
            reference_sha256=hashlib.sha256(
                _json([identity for identity, _ in references])
            ).hexdigest(),
            state_sha256=state_digest,
            observation_sha256=digest,
            observation_ref=str(path),
        )
        return dict(risk=risk, reference=reference, gaps=gaps)
