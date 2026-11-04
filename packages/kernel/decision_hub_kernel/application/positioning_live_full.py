"""Full live observation beside the immutable single-source research sampler."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.request import getproxies

from ..ports.positioning import PositioningSnapshotV1
from ..ports.positioning_full import FundingObservationV1, full_thresholds_sha256
from ..ports.positioning_risk_v2 import PositioningRiskInputV2
from .positioning_features import PositioningFeaturesV1, PositioningRow
from .positioning_full_features import compose_full_features
from .positioning_funding import compute_funding
from .positioning_liquidation_evidence import confirm_liquidation
from .positioning_live import PositioningLiveSampler
from .positioning_risk_v2 import risk_basis


def full_risk_fields(value: dict[str, Any]) -> dict[str, Any]:
    full = value.get("live_observation") or {}
    crowding = full.get("crowding", {})
    return dict(
        data_as_of=full.get("as_of"), source_times=value.get("source_times", {}),
        features=full.get("values", {}), long_crowding=crowding.get("long"),
        short_crowding=crowding.get("short"), state=full.get("state", "unknown"),
        state_conditions=full.get("state_conditions", {}), validated_states=(),
        liquidation_reference=value.get("liquidation_reference", {}),
        **value.get("liquidation", {}),
    )


def bind_full_result(
    proxy: dict[str, Any], full: dict[str, Any], root: Path, *, inputs: dict[str, Any],
) -> dict[str, Any]:
    full = full | dict(config_sha256=full_thresholds_sha256())
    result = proxy | dict(feature_semantics="binance-research-proxy.v1", live_observation=full)
    at = datetime.fromisoformat(full["as_of"])
    sample = PositioningRiskInputV2.model_validate(dict(
        scope_id="positioning:" + proxy["symbol"], as_of=at,
        input_ref="pending", input_hash="0" * 64, **full_risk_fields(result)))
    proof = dict(schema_version="positioning-full-input.v2", symbol=proxy["symbol"],
                 as_of=full["as_of"], live_observation=full,
                 risk_basis=risk_basis(sample), source_inputs=inputs,
                 liquidation_reference=proxy.get("liquidation_reference", {}),
                 research_proxy=dict(input_ref=proxy.get("input_ref"),
                                     input_sha256=proxy.get("input_sha256")))
    raw = json.dumps(proof, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    digest = hashlib.sha256(raw).hexdigest()
    folder = root / "inputs-full"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (digest + ".json")
    if target.exists() and target.read_bytes() != raw:
        raise ValueError("positioning_full_input_content_conflict")
    if not target.exists():
        target.write_bytes(raw)
    result["live_observation"] = full | dict(input_ref=str(target), input_sha256=digest)
    return result


def bind_unavailable_result(value: dict[str, Any], root: Path) -> dict[str, Any]:
    at = datetime.fromisoformat(value["as_of"])
    legacy = PositioningFeaturesV1(at, {}, None, None, "unknown", {}, ())
    full = compose_full_features(legacy, compute_funding([], as_of=at), dict(
        truth="unknown", evidence=None, reasons=["positioning_collection_unavailable"]))
    return bind_full_result(value, full.model_dump(mode="json"), root, inputs={})


def _cadence(rows: Sequence[PositioningRow], index: int) -> int | None:
    neighbor = index - 1 if index else 1
    if neighbor >= len(rows):
        return None
    seconds = abs((rows[index].period_end - rows[neighbor].period_end).total_seconds())
    return 28800 if abs(seconds - 28800) <= 30 else None


def _historical_funding(
    symbol: str, rows: Sequence[PositioningRow], history: dict[str, Any], tail_sha: str | None,
) -> list[FundingObservationV1]:
    references = sorted((row for row in rows if row.metric == "funding_rate" and row.reference),
                        key=lambda row: row.period_end)
    result = []
    for index, row in enumerate(references):
        digest = history.get("manifest_sha256") if row.available_at is None else tail_sha
        if row.value is None or digest is None:
            continue
        result.append(FundingObservationV1.model_validate(dict(
            symbol=symbol, venue="binance", kind="reference", rate=row.value,
            period_end=row.period_end, available_at=row.available_at or row.period_end,
            cadence_seconds=_cadence(references, index), settlement_at=row.period_end,
            source_url="positioning-verified://" + digest, raw_sha256=digest,
            source_evidence_kind=("verified_history_manifest" if row.available_at is None
                                  else "verified_incremental_tail"),
            raw_fields=dict(parent_history_manifest_sha=str(history.get("manifest_sha256")),
                            parent_tail_sha256=str(tail_sha),
                            cadence_basis="adjacent_source_periods"))))
    return result


def _current_funding(
    snapshots: Sequence[PositioningSnapshotV1], archive: Any,
    references: Sequence[FundingObservationV1],
) -> list[FundingObservationV1]:
    result = []
    for row in snapshots:
        if (row.metric != "funding_rate" or row.venue not in ("binance", "okx")
                or row.status != "ok" or row.value is None or row.period_end is None
                or row.raw_sha256 is None):
            continue
        body = json.loads(archive.read("raw://sha256/" + row.raw_sha256))
        payload = body if row.venue == "binance" else body["data"][0]
        settlement, cadence = None, None
        if row.venue == "okx" and payload.get("fundingTime") and payload.get("nextFundingTime"):
            settlement = datetime.fromtimestamp(int(payload["fundingTime"]) / 1000, UTC)
            cadence = (int(payload["nextFundingTime"]) - int(payload["fundingTime"])) // 1000
        elif row.venue == "binance" and payload.get("nextFundingTime"):
            settlement = datetime.fromtimestamp(int(payload["nextFundingTime"]) / 1000, UTC)
            known = [item for item in references if item.venue == "binance"]
            cadence = known[-1].cadence_seconds if known else None
        result.append(FundingObservationV1(
            symbol=row.symbol, venue=row.venue, kind="current", rate=row.value,
            period_end=row.period_end, available_at=row.fetched_at, cadence_seconds=cadence,
            settlement_at=settlement, source_url=row.source_url, raw_sha256=row.raw_sha256,
            raw_fields={key: str(payload[key]) for key in (
                "fundingTime", "nextFundingTime", "method", "formulaType") if key in payload}))
    return result


class PositioningFullLiveSampler(PositioningLiveSampler):
    def __init__(self, *, funding_root: Path | None = None, evidence_reader: Any = None,
                 **kwargs: Any) -> None:
        from packages.provider_adapters.market.positioning_funding_history import OkxFundingHistory

        super().__init__(**kwargs)
        self.evidence_reader = evidence_reader
        self.funding_history = OkxFundingHistory(
            funding_root or self.root / "funding-history", transport=kwargs.get("transport"),
            proxy=getproxies().get("https") if kwargs.get("transport") is None else None,
            clock=self.clock)
        self._full_inputs: dict[str, tuple[PositioningFeaturesV1, list[PositioningRow],
                                          Sequence[PositioningSnapshotV1]]] = {}

    def _features(self, historical: list[PositioningRow], tail: list[PositioningRow],
                  snapshots: Sequence[PositioningSnapshotV1], as_of: datetime
                  ) -> tuple[PositioningFeaturesV1, list[PositioningRow]]:
        legacy, visible = super()._features(historical, tail, snapshots, as_of)
        if snapshots:
            self._full_inputs[snapshots[0].symbol] = legacy, visible, snapshots
        return legacy, visible

    def _funding_proof(self, symbol: str) -> dict[str, Any]:
        folder = self.funding_history.root / symbol
        pointer = folder / "latest.json"
        if not pointer.exists():
            return {}
        metadata = json.loads(pointer.read_bytes())
        target = folder / metadata["file"]
        if (Path(metadata["file"]).name != metadata["file"] or
                hashlib.sha256(target.read_bytes()).hexdigest() != metadata["sha256"]):
            raise ValueError("positioning_full_funding_store_invalid")
        return dict(path=str(target), sha256=metadata["sha256"])

    async def __call__(self, symbol: str, *, refresh_proxy: bool = True) -> dict[str, Any]:
        if refresh_proxy:
            self._refresh_proxy()
        self.funding_history.proxy = self.adapter.proxy
        historical, funding_gaps = await self.funding_history.update(symbol, as_of=self.clock())
        proxy = await super().__call__(symbol, refresh_proxy=False)
        at = datetime.fromisoformat(proxy["as_of"])
        if symbol not in self._full_inputs:
            return bind_unavailable_result(proxy, self.root)
        legacy, rows, snapshots = self._full_inputs.pop(symbol)
        original = self.history.proof(symbol)
        references = _historical_funding(symbol, rows, original, self.tail.digests.get(symbol))
        current = _current_funding(snapshots, self.liquidation.raw_archive, references)
        funding = compute_funding([*references, *historical, *current], as_of=at)
        prior = self.evidence_reader.recent_liquidation_evidence(
            symbol, as_of=at) if self.evidence_reader is not None else None
        confirmation = confirm_liquidation(dict(
            risk=proxy["liquidation"], reference=proxy["liquidation_reference"]), prior, as_of=at)
        full = compose_full_features(legacy, funding, confirmation).model_dump(mode="json")
        proxy["gaps"].extend(funding_gaps)
        proxy["gaps"].extend("positioning_full_missing:" + name for name in full["missing"])
        return bind_full_result(proxy, full, self.root, inputs=dict(
            history=original, tail_sha256=self.tail.digests.get(symbol),
            funding_history=self._funding_proof(symbol)))
