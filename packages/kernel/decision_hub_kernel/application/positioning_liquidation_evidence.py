"""Bounded, read-only corroboration of real liquidation spikes within the OI window."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from packages.provider_adapters.research.raw_capture import RawBodyArchive

from ..persistence.db import Database, as_utc
from ..persistence.risk_records import RiskConditionEvaluationRecord, RiskMonitorPlanRecord
from ..ports.positioning import PositioningSnapshotV1
from ..ports.positioning_risk import PositioningRiskInputV1
from ..ports.positioning_risk_v2 import PositioningRiskInputV2
from .positioning_risk_v2 import risk_basis


def _json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _at(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError("positioning_liquidation_evidence_timezone_required")
    return result.astimezone(UTC)


def _unknown(reason: str) -> dict[str, Any]:
    return dict(truth="unknown", evidence=None, reasons=[reason])


def _read_failure(error: SQLAlchemyError) -> dict[str, Any]:
    cause = error.orig if isinstance(error, DBAPIError) else error.__cause__
    detail = f"{type(error).__name__}"
    if cause is not None:
        detail += f":{type(cause).__name__}:{cause}"
    else:
        detail += f":{error}"
    return _unknown("positioning_liquidation_historical_read_failed:" + detail)


def _read_gaps(prior: dict[str, Any] | None) -> list[str]:
    return [
        reason
        for reason in (prior or {}).get("reasons", [])
        if isinstance(reason, str)
        and reason.startswith("positioning_liquidation_historical_read_failed:")
    ]


def _read(path: Path, digest: str) -> dict[str, Any]:
    if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        raise ValueError("positioning_liquidation_evidence_identity_invalid")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("positioning_liquidation_evidence_sha256_mismatch")
    result: dict[str, Any] = json.loads(raw)
    return result


def _observation(
    root: Path,
    archive: RawBodyArchive,
    symbol: str,
    digest: str,
    *,
    as_of: datetime,
) -> dict[str, Any]:
    value = _read(root / symbol / "observations" / (digest + ".json"), digest)
    if value["schema_version"] != "positioning-liquidation.v1" or value["symbol"] != symbol:
        raise ValueError("positioning_liquidation_evidence_scope_mismatch")
    start, end, observed = (
        _at(value[key]) for key in ("window_start", "window_end", "observed_at")
    )
    if end - start != timedelta(hours=1) or end > as_of or observed != end:
        raise ValueError("positioning_liquidation_evidence_time_invalid")
    rows = [PositioningSnapshotV1.model_validate(item) for item in value["snapshots"]]
    sides = {row.metric: row for row in rows}
    if set(sides) != {"liq_long_1h", "liq_short_1h"} or len(rows) != 2:
        raise ValueError("positioning_liquidation_evidence_sides_missing")
    if value["status"] != "complete":
        raise ValueError("positioning_liquidation_evidence_incomplete")
    for side, label in (("liq_long_1h", "long"), ("liq_short_1h", "short")):
        row = sides[side]
        if (
            row.symbol != symbol
            or row.venue != "okx"
            or row.status != "ok"
            or row.fetched_at != end
            or row.period_end is None
            or row.period_end > end
            or row.coverage_start is None
            or row.coverage_start > start
            or row.coverage_end is None
            or row.coverage_end < end
            or row.coverage_end > as_of
            or row.value is None
            or float(row.value) != float(value[label])
        ):
            raise ValueError("positioning_liquidation_evidence_coverage_invalid")
        archive.read("raw://sha256/" + str(row.raw_sha256))
    return value


def _references(
    root: Path,
    archive: RawBodyArchive,
    reference: dict[str, Any],
    current: dict[str, Any],
) -> list[tuple[str, dict[str, Any]]]:
    symbol, observed = reference["symbol"], _at(reference["as_of"])
    state = _read(
        root / symbol / ("state-" + reference["state_sha256"] + ".json"), reference["state_sha256"]
    )
    if (
        state["schema_version"] != "positioning-liquidation.v1"
        or state["symbol"] != symbol
        or _at(state["updated_at"]) > observed
        or len(state["hours"]) > 722
    ):
        raise ValueError("positioning_liquidation_evidence_state_invalid")
    low, high = observed - timedelta(days=30), observed.replace(minute=0, second=0, microsecond=0)
    before = _at(current["window_start"])
    result: list[tuple[str, dict[str, Any]]] = []
    for hour, record in sorted(state["hours"].items()):
        digest = record.get("reference_ref")
        if not digest or digest == reference["observation_sha256"]:
            continue
        row = _observation(root, archive, symbol, digest, as_of=observed)
        if (
            _at(row["window_start"]) >= low
            and _at(row["window_end"]) <= high
            and _at(hour) < high
            and _at(row["window_end"]) <= before
        ):
            result.append((digest, row))
    if len(result) > 720 or len({digest for digest, _ in result}) != len(result):
        raise ValueError("positioning_liquidation_evidence_reference_limit")
    ordered = sorted(result, key=lambda item: item[1]["window_start"])
    if any(
        _at(left[1]["window_end"]) > _at(right[1]["window_start"])
        for left, right in zip(ordered, ordered[1:], strict=False)
    ):
        raise ValueError("positioning_liquidation_evidence_reference_overlap")
    if (
        hashlib.sha256(_json([digest for digest, _ in result])).hexdigest()
        != (reference["reference_sha256"])
    ):
        raise ValueError("positioning_liquidation_evidence_reference_sha256_mismatch")
    return result


def _verify(
    root: Path,
    archive: RawBodyArchive,
    reference: dict[str, Any],
    risk: dict[str, Any],
    *,
    as_of: datetime,
) -> dict[str, Any]:
    symbol, at = reference["symbol"], _at(reference["as_of"])
    if (
        symbol not in ("BTCUSDT", "ETHUSDT")
        or at > as_of
        or reference.get("schema_version") != "positioning-liquidation.v1"
        or reference.get("status") != "ready"
    ):
        raise ValueError("positioning_liquidation_evidence_future_or_symbol")
    digest = reference["observation_sha256"]
    path = root / symbol / "observations" / (digest + ".json")
    if Path(reference["observation_ref"]).resolve() != path.resolve():
        raise ValueError("positioning_liquidation_evidence_path_mismatch")
    current = _observation(root, archive, symbol, digest, as_of=at)
    start, end = (_at(current[key]) for key in ("window_start", "window_end"))
    if start < as_of - timedelta(hours=24) or end > as_of or at - end > timedelta(minutes=15):
        raise ValueError("positioning_liquidation_evidence_outside_oi_window")
    references = _references(root, archive, reference, current)
    values = sorted(max(float(row["long"]), float(row["short"])) for _, row in references)
    if len(values) < 168:
        raise ValueError("positioning_liquidation_evidence_warmup_insufficient")
    percentile = values[math.ceil(0.99 * len(values)) - 1]
    expected = dict(
        liquidation_complete=True,
        liquidation_reference_hours=len(values),
        liquidation_long_1h=float(current["long"]),
        liquidation_short_1h=float(current["short"]),
        liquidation_percentile99=percentile,
    )
    if (
        percentile <= 0
        or reference["reference_hours"] != len(values)
        or any(risk.get(key) != value for key, value in expected.items())
    ):
        raise ValueError("positioning_liquidation_evidence_risk_binding_mismatch")
    value = max(float(current["long"]), float(current["short"]))
    if value < percentile:
        raise ValueError("positioning_liquidation_evidence_not_spike")
    return dict(
        symbol=symbol,
        window_start=start.isoformat(),
        window_end=end.isoformat(),
        known_at=at.isoformat(),
        percentile99=percentile,
        value=value,
        reference_hours=len(values),
        reference=reference,
        risk=expected,
    )


def _inferred(summary: dict[str, Any], *, as_of: datetime) -> dict[str, Any]:
    reference = summary["reference"]
    root = Path(reference["observation_ref"]).resolve().parents[2]
    archive = RawBodyArchive(root.parent / "captures" / "raw")
    return _verify(root, archive, reference, summary["risk"], as_of=as_of)


def confirm_liquidation(
    current_summary: dict[str, Any],
    prior: dict[str, Any] | None,
    *,
    as_of: datetime,
) -> dict[str, Any]:
    if as_of.utcoffset() is None:
        raise ValueError("positioning_liquidation_evidence_timezone_required")
    for kind, summary in (("current", current_summary), ("historical", None)):
        if summary is None:
            if not prior or prior.get("truth") != "true" or not prior.get("evidence"):
                continue
            summary = prior["evidence"]
        try:
            evidence = _inferred(summary, as_of=as_of)
            evidence["kind"] = kind
            if kind == "historical" and prior is not None:
                evidence["evaluation_id"] = prior["evidence"]["evaluation_id"]
            return dict(truth="true", evidence=evidence, reasons=_read_gaps(prior))
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            continue
    result = _unknown("positioning_liquidation_confirmation_unavailable")
    result["reasons"].extend(_read_gaps(prior))
    return result


class PositioningLiquidationEvidenceReader:
    def __init__(
        self,
        database: Database,
        liquidation_root: Path,
        *,
        raw_archive: RawBodyArchive,
    ) -> None:
        self.database, self.root, self.archive = database, liquidation_root, raw_archive

    def recent_liquidation_evidence(self, symbol: str, *, as_of: datetime) -> dict[str, Any]:
        if as_of.utcoffset() is None or symbol not in ("BTCUSDT", "ETHUSDT"):
            raise ValueError("positioning_liquidation_evidence_scope_or_timezone_invalid")
        try:
            with self.database.session() as session:
                row = (
                    session.query(RiskConditionEvaluationRecord)
                    .join(
                        RiskMonitorPlanRecord,
                        RiskMonitorPlanRecord.plan_id == RiskConditionEvaluationRecord.plan_id,
                    )
                    .filter(
                        RiskMonitorPlanRecord.scope_id == "positioning:" + symbol,
                        RiskConditionEvaluationRecord.rule_version.in_(
                            ("positioning.liquidation.spike.v1", "positioning.liquidation.spike.v2")
                        ),
                        RiskConditionEvaluationRecord.truth_state == "true",
                        RiskConditionEvaluationRecord.evaluated_at <= as_of,
                        RiskConditionEvaluationRecord.evaluated_at >= as_of - timedelta(hours=24),
                    )
                    .order_by(RiskConditionEvaluationRecord.evaluated_at.desc())
                    .limit(300)
                    .all()
                )
                candidates = [self._candidate(item, symbol, as_of) for item in row]
        except SQLAlchemyError as error:
            return _read_failure(error)
        for candidate in candidates:
            if candidate is None:
                continue
            try:
                reference, risk, identity = candidate
                evidence = _verify(self.root, self.archive, reference, risk, as_of=as_of)
                evidence.update(evaluation_id=identity, kind="historical")
                return dict(truth="true", evidence=evidence, reasons=[])
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                return _unknown("positioning_liquidation_historical_original_invalid")
        return _unknown("positioning_liquidation_historical_confirmation_missing")

    @staticmethod
    def _candidate(
        row: RiskConditionEvaluationRecord,
        symbol: str,
        as_of: datetime,
    ) -> tuple[dict[str, Any], dict[str, Any], str] | None:
        try:
            sample = json.loads(row.input_json)
            if row.rule_version.endswith(".v2"):
                parsed = PositioningRiskInputV2.model_validate(sample)
            else:
                parsed = PositioningRiskInputV1.model_validate(sample)
            if (
                sample["scope_id"] != "positioning:" + symbol
                or sample["input_hash"] != row.input_hash
                or _at(sample["as_of"]) > as_utc(row.evaluated_at)
                or _at(sample["data_as_of"]) > as_utc(row.evaluated_at)
                or any(
                    parsed.source_times.get(venue) is None
                    or not 0
                    <= (
                        as_utc(row.evaluated_at) - _at(sample["source_times"][venue])
                    ).total_seconds()
                    <= 900
                    for venue in ("binance", "okx")
                )
            ):
                return None
            proof = _read(Path(sample["input_ref"]), row.input_hash)
            if isinstance(parsed, PositioningRiskInputV2) and proof.get("risk_basis") != risk_basis(
                parsed
            ):
                return None
            reference = proof["liquidation_reference"]
            if (
                proof["symbol"] != symbol
                or reference["symbol"] != symbol
                or _at(reference["as_of"]) > as_utc(row.evaluated_at)
                or _at(proof["as_of"]) != _at(reference["as_of"])
                or _at(sample["data_as_of"]) != _at(reference["as_of"])
            ):
                return None
            return reference, sample, row.evaluation_id
        except (OSError, ValueError, KeyError, TypeError):
            return None
