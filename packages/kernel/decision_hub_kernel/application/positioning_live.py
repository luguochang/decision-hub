"""Public capture, current M0 baseline and frozen positioning JSON inference."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from urllib.request import getproxies

import httpx

from packages.kernel.decision_hub_kernel.ports.positioning import PositioningSnapshotV1
from packages.provider_adapters.market.positioning import PositioningAdapter
from packages.provider_adapters.market.positioning_history import (
    HistoryWindow,
    PublicTail,
    merge_rows,
)
from packages.provider_adapters.research.raw_capture import (
    CaptureBatch,
    RawBodyArchive,
    capture_scope,
)

from .positioning_clock import observe_source_clock
from .positioning_features import (
    PositioningFeaturesV1,
    PositioningRow,
    compute_features,
    row_from_snapshot,
)
from .positioning_liquidation import PositioningLiquidationAccumulator
from .positioning_probability import PositioningModelV1, load_model, predict_positioning
from .positioning_validation import validation_reasons

_INDEX = Path(__file__).resolve().parents[4] / "packs/positioning/model.v1.json"
_TAILS = ("up_3pct", "down_3pct", "up_5pct", "down_5pct")


def current_threshold(minutes: Mapping[datetime, float], *, as_of: datetime) -> float | None:
    end = as_of.replace(second=0, microsecond=0)
    closes = [minutes.get(end - timedelta(minutes=1440 - i)) for i in range(1441)]
    if any(value is None or not math.isfinite(value) or value <= 0 for value in closes):
        return None
    prices = [float(value) for value in closes if value is not None]
    variance = math.fsum(math.log(b / a) ** 2 for a, b in zip(prices, prices[1:], strict=False))
    theta = 0.25 * math.sqrt(variance) * math.sqrt(14400 / 86400)
    return theta if theta > 0 else None


def current_baseline(
    bars: Mapping[datetime, float], *, as_of: datetime, theta: float
) -> dict[str, float] | None:
    if not math.isfinite(theta) or theta <= 0:
        return None
    counts, total = [0, 0, 0], 0
    for start in sorted(bars):
        if (
            start.hour % 4
            or start.minute
            or start.second
            or start.microsecond
            or start < as_of - timedelta(days=90)
            or start + timedelta(hours=4) > as_of
        ):
            continue
        path = [bars.get(start + timedelta(hours=i)) for i in range(5)]
        if any(price is None or price <= 0 or not math.isfinite(price) for price in path):
            continue
        ret = float(path[-1]) / float(path[0]) - 1  # type: ignore[arg-type]
        counts[0 if ret > theta else 2 if ret < -theta else 1] += 1
        total += 1
    return (
        {
            name: (count + 1) / (total + 3)
            for name, count in zip(("up", "neutral", "down"), counts, strict=True)
        }
        if total
        else None
    )


def source_times(
    snapshots: Sequence[PositioningSnapshotV1], *, as_of: datetime | None = None
) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    now = as_of or datetime.now(UTC)
    required = {"oi_value", "global_ls_ratio", "taker_ratio", "funding_rate"}
    for venue in ("binance", "okx"):
        rows = {row.metric: row for row in snapshots if row.venue == venue}
        complete = all(
            name in rows
            and rows[name].status == "ok"
            and rows[name].period_end is not None
            and 0 <= (now - rows[name].fetched_at).total_seconds() <= 900
            and 0
            <= (now - cast(datetime, rows[name].period_end)).total_seconds()
            <= (28830 if name == "funding_rate" else 900)
            for name in required
        )
        result[venue] = (
            min(rows[name].fetched_at for name in required).isoformat() if (complete) else None
        )
    return result


def _metric(row: PositioningSnapshotV1) -> dict[str, Any]:
    return dict(
        venue=row.venue,
        metric=row.metric,
        value=str(row.value) if row.value is not None else None,
        status=row.status,
        period_end=row.period_end.isoformat() if row.period_end else None,
        fetched_at=row.fetched_at.isoformat(),
        source_url=row.source_url,
        error_code=row.error_code,
        raw_sha256=row.raw_sha256,
        coverage=dict(
            start=row.coverage_start.isoformat() if row.coverage_start else None,
            end=row.coverage_end.isoformat() if row.coverage_end else None,
        )
        if row.metric.startswith("liq_")
        else None,
    )


class PositioningLiveSampler:
    def __init__(
        self,
        *,
        root: Path,
        history_root: Path = Path("D:/DH-positioning-data"),
        model_index: Path = _INDEX,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.root, self.model_index = root, model_index
        self.clock = clock or (lambda: datetime.now(UTC))
        self.sleep = sleep
        self._use_system_proxy = transport is None
        proxy = getproxies().get("https") if transport is None else None
        self.adapter = PositioningAdapter(transport=transport, proxy=proxy, clock=self.clock)
        self.history = HistoryWindow(history_root)
        self.tail = PublicTail(root / "tail", transport=transport, proxy=proxy, clock=self.clock)
        self.liquidation = PositioningLiquidationAccumulator(
            root / "liquidation", raw_archive=RawBodyArchive(root / "captures" / "raw")
        )
        self.model: PositioningModelV1 | None = None
        self.states: dict[str, Any] = {}
        self.index: dict[str, Any] = {}
        self.model_error: str | None = None
        self._load_frozen()

    def _load_frozen(self) -> None:
        try:
            index = json.loads(self.model_index.read_bytes())
            model = load_model(Path(index["model_path"]), expected_sha256=index["model_sha256"])
            now = self.clock()
            if index.get("known_at") and datetime.fromisoformat(index["known_at"]) > now:
                raise ValueError("positioning_model_not_known_at")
            states = {}
            for name in ("states", "paper", "walk_forward"):
                raw = Path(index[name + "_path"]).read_bytes()
                if hashlib.sha256(raw).hexdigest() != index[name + "_sha256"]:
                    raise ValueError("positioning_" + name + "_sha256_mismatch")
                body = json.loads(raw)
                if body.get("known_at") and datetime.fromisoformat(body["known_at"]) > now:
                    raise ValueError("positioning_" + name + "_not_known_at")
                if name == "states":
                    states = body["states"]
            self.model, self.states, self.index = model, states, index
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.model_error = "positioning_model_unavailable:" + type(error).__name__

    def model_info(self) -> dict[str, Any]:
        if self.model is None:
            return dict(
                status="unavailable",
                model_version=None,
                training_cutoff=None,
                reasons=[self.model_error or "positioning_model_not_loaded"],
            )
        evidence = self.model.payload["qualification"]
        failed = [str(i) for i in range(1, 6) if evidence.get("gates", {}).get(str(i)) is not True]
        qualified = evidence.get("qualified") is True and not failed
        return dict(
            status="qualified" if qualified else "not_qualified",
            model_version=self.model.version,
            training_cutoff=self.index["training_cutoff"],
            reasons=[] if qualified else validation_reasons(evidence),
        )

    def validated_states(self, symbol: str) -> tuple[str, ...]:
        if self.model is None:
            return ()
        values = self.states.get(symbol, {})
        result = []
        for state in ("A", "B", "D"):
            tails = values.get(state, {}).get("horizons", {}).get("4", {}).get("tails", {})
            names = (
                ("down_3pct",)
                if state == "A"
                else ("up_3pct",)
                if state == "B"
                else ("up_3pct", "down_3pct")
            )
            if any(tails.get(name, {}).get("protective") is True for name in names):
                result.append(state)
        return tuple(result)

    def _persist_capture(self, entry: dict[str, Any]) -> None:
        folder = self.root / "captures"
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "metadata.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(
                json.dumps(
                    entry, default=lambda value: value.isoformat(), sort_keys=True, allow_nan=False
                )
                + "\n"
            )

    def _refresh_proxy(self) -> None:
        if self._use_system_proxy:
            proxy = getproxies().get("https")
            self.adapter.proxy = proxy
            self.tail.proxy = proxy

    async def __call__(self, symbol: str, *, refresh_proxy: bool = True) -> dict[str, Any]:
        if symbol not in ("BTCUSDT", "ETHUSDT"):
            raise ValueError("positioning_symbol_unsupported")
        if refresh_proxy:
            self._refresh_proxy()
        batch = CaptureBatch(
            "positioning:" + symbol + ":" + uuid.uuid4().hex,
            "positioning-live.v1",
            RawBodyArchive(self.root / "captures" / "raw"),
            self._persist_capture,
        )
        gaps, historical = [], []
        try:
            historical = self.history.load(symbol, as_of=self.clock())
        except (OSError, ValueError, KeyError) as error:
            gaps.append("positioning_history_unavailable:" + type(error).__name__)
        with capture_scope(batch):
            tail, tail_gaps = await self.tail.update(symbol, historical, as_of=self.clock())
            snapshots = await self.adapter.fetch(symbol)
        gaps.extend(tail_gaps)
        gaps.extend(
            "positioning_metric_" + row.status + ":" + row.venue + ":" + row.metric
            for row in snapshots
            if row.status != "ok"
        )
        observation = await observe_source_clock(snapshots, clock=self.clock, sleep=self.sleep)
        as_of = datetime.fromisoformat(observation["as_of"])
        gaps.extend(observation["gaps"])
        features, visible = self._features(historical, tail, snapshots, as_of)
        gaps.extend("positioning_feature_missing:" + name for name in features.missing)
        inference = self._infer(symbol, features, visible, as_of)
        gaps.extend(inference.pop("gaps"))
        times = source_times(snapshots, as_of=as_of)
        gaps.extend(
            "positioning_source_stale:" + venue for venue, at in times.items() if at is None
        )
        liquidation = self.liquidation.observe(symbol, snapshots, as_of=as_of)
        gaps.extend(liquidation["gaps"])
        digest, input_path = self._save_input(
            symbol, features, inference, as_of, liquidation["reference"], observation
        )
        return dict(
            symbol=symbol,
            as_of=as_of.isoformat(),
            features=features.values,
            features_meta=dict(sample_count=features.sample_count, missing=list(features.missing)),
            state=features.state,
            crowding=dict(long=features.long_crowding, short=features.short_crowding),
            metrics=[_metric(row) for row in snapshots],
            source_times=times,
            gaps=gaps,
            input_sha256=digest,
            input_ref=str(input_path),
            validated_states=self.validated_states(symbol),
            liquidation=liquidation["risk"],
            liquidation_reference=liquidation["reference"],
            source_clock=observation,
            **inference,
        )

    def _features(
        self,
        historical: list[PositioningRow],
        tail: list[PositioningRow],
        snapshots: Sequence[PositioningSnapshotV1],
        as_of: datetime,
    ) -> tuple[PositioningFeaturesV1, list[PositioningRow]]:
        current = [row for item in snapshots if (row := row_from_snapshot(item)) is not None]
        rows = merge_rows(historical, tail, current)
        visible = [row for row in rows if row.period_end <= as_of and row.visible_at <= as_of]
        features = compute_features(
            [row for row in visible if row.metric != "minute_close"], as_of=as_of
        )
        return features, visible

    def _save_input(
        self,
        symbol: str,
        features: PositioningFeaturesV1,
        inference: dict[str, Any],
        as_of: datetime,
        liquidation_reference: dict[str, Any],
        source_clock: dict[str, Any],
    ) -> tuple[str, Path]:
        proof = dict(
            symbol=symbol,
            liquidation_reference=liquidation_reference,
            source_clock=source_clock,
            history=self.history.proof(symbol),
            tail_sha256=self.tail.digests.get(symbol),
            captures_metadata_sha256=hashlib.sha256(
                (self.root / "captures" / "metadata.jsonl").read_bytes()
            ).hexdigest(),
            model_sha256=self.model.sha256 if self.model else None,
            features=features.values,
            features_meta=dict(sample_count=features.sample_count, missing=list(features.missing)),
            as_of=as_of.isoformat(),
            inference=inference,
        )
        raw = json.dumps(proof, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        digest = hashlib.sha256(raw).hexdigest()
        folder = self.root / "inputs"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (digest + ".json")
        path.write_bytes(raw)
        return digest, path

    def _infer(
        self, symbol: str, features: PositioningFeaturesV1, rows: list[Any], as_of: datetime
    ) -> dict[str, Any]:
        default = dict(
            status="unavailable",
            model_version=self.model.version if self.model else None,
            probabilities=None,
            reference_probabilities=None,
            tail=dict.fromkeys(_TAILS),
            gaps=[],
        )
        minutes = {
            row.period_end: float(row.value)
            for row in rows
            if (row.metric == "minute_close" and row.value is not None)
        }
        theta = current_threshold(minutes, as_of=as_of)
        if theta is None:
            return default | dict(gaps=["positioning_live_threshold_unavailable"])
        bars = {
            row.period_end: float(row.value)
            for row in rows
            if (row.metric == "close" and row.value is not None)
        }
        base = current_baseline(bars, as_of=as_of, theta=theta)
        if base is None:
            return default | dict(gaps=["positioning_live_baseline_unavailable"])
        if self.model is None:
            return default | dict(probabilities=base, gaps=[self.model_error])
        result = predict_positioning(
            self.model, features, symbol=symbol, base_probabilities=base, threshold_fraction=theta
        )
        return {key: result[key] for key in default if key != "gaps"} | dict(
            gaps=[] if result["status"] != "unavailable" else [str(result["reason"])]
        )
