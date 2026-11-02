"""Five-minute positioning collection and read-only, hash-bound page snapshots."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ..persistence.db import Database, as_utc
from ..persistence.risk_records import RiskAlertRecord, RiskMonitorPlanRecord
from ..ports.positioning_risk import PositioningRiskConditionV1, PositioningRiskInputV1
from ..ports.positioning_risk_v2 import PositioningRiskConditionV2, PositioningRiskInputV2
from .positioning_clock import PositioningClockDueError, wait_until_clock
from .positioning_live_full import bind_unavailable_result, full_risk_fields
from .positioning_risk_monitor import PositioningRiskClaim, PositioningRiskMonitorService
from .positioning_storage_retry import (
    Checkpoint,
    CollectionWriteWindow,
    fresh_initial_begin_probe,
    retry_initial_begin,
)
from .risk_monitor import canonical_json, content_hash

SYMBOLS = ("BTCUSDT", "ETHUSDT")
RULES = (
    "crowding.long.high",
    "crowding.short.high",
    "deleverage.done",
    "vol.compression",
    "liquidation.spike",
    "data.stale",
)
TAILS = ("up_3pct", "down_3pct", "up_5pct", "down_5pct")


def _empty(symbol: str) -> dict[str, Any]:
    return dict(
        instrument_id=symbol.removesuffix("USDT") + "-USDT-SWAP",
        symbol=symbol,
        as_of=None,
        status="unavailable",
        model_version=None,
        probabilities=None,
        reference_probabilities=None,
        tail=dict.fromkeys(TAILS),
        crowding={"long": None, "short": None},
        state="unknown",
        metrics=[],
        alerts=[],
        gaps=["positioning_not_collected"],
    )


def _model_unknown() -> dict[str, Any]:
    return dict(
        status="unavailable",
        model_version=None,
        training_cutoff=None,
        reasons=["positioning_model_not_loaded"],
    )


def _alert_view(row: RiskAlertRecord) -> dict[str, Any]:
    payload = json.loads(row.payload_json)
    result = dict(
        rule_id=row.rule_version.removeprefix("positioning.").removesuffix(".v1").removesuffix(".v2"),
        state="resolved" if row.closed_at else "active",
        observed_at=as_utc(row.observed_at).isoformat(), message=payload["message"])
    if payload.get("schema_version") == "positioning-risk-alert.v2":
        result.update({key: payload[key] for key in (
            "alarm_kind", "observation_message", "protection") if key in payload})
    return result


def _risk_input(
    value: dict[str, Any], rule: PositioningRiskConditionV1 | PositioningRiskConditionV2,
    claim: PositioningRiskClaim,
) -> PositioningRiskInputV1 | PositioningRiskInputV2:
    if isinstance(rule, PositioningRiskConditionV2):
        full = value["live_observation"]
        return PositioningRiskInputV2.model_validate(dict(
            scope_id=rule.scope_id, as_of=claim.as_of, input_ref=full["input_ref"],
            input_hash=full["input_sha256"], **full_risk_fields(value)))
    fields = dict(
        scope_id=rule.scope_id,
        as_of=claim.as_of,
        data_as_of=datetime.fromisoformat(value["as_of"]) if value["metrics"] else None,
        source_times=value.get("source_times", {}),
        features=value.get("features", {}),
        long_crowding=value["crowding"]["long"],
        short_crowding=value["crowding"]["short"],
        state=value["state"],
        validated_states=value.get("validated_states", ()),
        input_ref=value.get("input_ref", "positioning://" + value["input_sha256"]),
        input_hash=value["input_sha256"],
    )
    fields.update(value.get("liquidation", {}))
    return PositioningRiskInputV1.model_validate(fields)


class PositioningRuntimeStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def record(self) -> dict[str, Any] | None:
        pointer = self.root / "latest.json"
        if not pointer.exists():
            return None
        meta = json.loads(pointer.read_text(encoding="utf-8"))
        name = meta["file"]
        if not isinstance(name, str) or Path(name).name != name or not name.endswith(".json"):
            raise ValueError("positioning_snapshot_path_invalid")
        data = (self.root / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != meta["sha256"]:
            raise ValueError("positioning_snapshot_hash_invalid")
        value: dict[str, Any] = json.loads(data)
        if value.get("schema_version") not in ("positioning-runtime.v1", "positioning-runtime.v2"):
            raise ValueError("positioning_snapshot_schema_invalid")
        return value

    def save(
        self,
        rows: list[dict[str, Any]],
        *,
        as_of: datetime,
        model: dict[str, Any] | None = None,
        collection_started_at: datetime | None = None,
    ) -> None:
        if as_of.utcoffset() is None:
            raise ValueError("positioning_snapshot_timezone_required")
        if any(row.get("symbol") not in SYMBOLS for row in rows):
            raise ValueError("positioning_snapshot_symbol_invalid")
        value = dict(
            schema_version=("positioning-runtime.v2" if any(
                "live_observation" in row for row in rows) else "positioning-runtime.v1"),
            as_of=as_of.isoformat(),
            instruments=rows,
            model=model or _model_unknown(),
        )
        if collection_started_at is not None:
            if collection_started_at.utcoffset() is None or collection_started_at > as_of:
                raise ValueError("positioning_collection_start_invalid")
            value["collection_started_at"] = collection_started_at.isoformat()
        data = canonical_json(value).encode("utf-8")
        digest = hashlib.sha256(data).hexdigest()
        self.root.mkdir(parents=True, exist_ok=True)
        name = f"snapshot-{as_of.strftime('%Y%m%dT%H%M%S%f')}-{digest[:16]}.json"
        target = self.root / name
        if target.exists() and target.read_bytes() != data:
            raise ValueError("positioning_snapshot_content_conflict")
        if not target.exists():
            target.write_bytes(data)
        temporary = self.root / f".latest-{uuid.uuid4().hex}.tmp"
        temporary.write_text(canonical_json(dict(file=name, sha256=digest)), encoding="utf-8")
        os.replace(temporary, self.root / "latest.json")

    def overview(self, owner_id: str, *, as_of: datetime) -> dict[str, Any]:
        if as_of.utcoffset() is None:
            raise ValueError("positioning_query_timezone_required")
        record = self.record()
        if record and datetime.fromisoformat(record["as_of"]) > as_of:
            record = None
        values = {row["symbol"]: row for row in record["instruments"]} if record else {}
        rows = []
        for symbol in SYMBOLS:
            row = _empty(symbol)
            if record and record["schema_version"] == "positioning-runtime.v2":
                row.update(live_observation=None, feature_semantics="binance-research-proxy.v1")
            source = values.get(symbol, {})
            row.update({key: value for key, value in source.items() if key in row})
            if (
                record
                and row["as_of"]
                and (as_of - datetime.fromisoformat(row["as_of"])).total_seconds() > 900
            ):
                row["gaps"] = [*row["gaps"], "positioning_snapshot_stale"]
            rows.append(row)
        return dict(
            schema_version=("positioning-overview.v2" if record and
                            record["schema_version"] == "positioning-runtime.v2"
                            else "positioning-overview.v1"),
            owner_id=owner_id,
            as_of=as_of.isoformat(),
            model=record["model"] if record else _model_unknown(),
            instruments=rows,
        )


def _writer(checkpoint: Checkpoint) -> Callable[[Any], datetime]:
    return lambda session: fresh_initial_begin_probe(session, checkpoint=checkpoint)


class PositioningMonitorRuntime:
    def __init__(
        self,
        database: Database,
        store: PositioningRuntimeStore,
        sampler: Callable[[str], Awaitable[dict[str, Any]]],
        *,
        clock: Callable[[], datetime] | None = None,
        model_info: Callable[[], dict[str, Any]] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        full_semantics: bool = False,
    ) -> None:
        self.full_semantics = full_semantics
        self.database, self.store, self.sampler = database, store, sampler
        self.clock = clock or (lambda: datetime.now(UTC))
        self.model_info = model_info or _model_unknown
        self.sleep, self.monotonic = sleep, monotonic
        self.monitor = PositioningRiskMonitorService(database, clock=self.clock)
        self.lock = asyncio.Lock()

    async def _sample(self, symbol: str) -> dict[str, Any]:
        try:
            value = await self.sampler(symbol)
            if value["symbol"] != symbol:
                raise ValueError("positioning_collected_symbol_mismatch")
            if self.full_semantics and not value.get("live_observation"):
                raise ValueError("positioning_full_observation_missing")
            return value
        except (OSError, ValueError, KeyError, TimeoutError) as error:
            at = self.clock().isoformat()
            value = _empty(symbol) | dict(
                as_of=at,
                features={},
                source_times={},
                input_sha256=content_hash([symbol, at, type(error).__name__]),
                gaps=["positioning_collection_failed:" + type(error).__name__],
            )
            return bind_unavailable_result(value, self.store.root) if self.full_semantics else value

    async def _evaluate(self, value: dict[str, Any], window: CollectionWriteWindow) -> int:
        count = 0
        state = (value["live_observation"]["state"] if self.full_semantics else value["state"])
        preferred = {"A": "crowding.long.high", "B": "crowding.short.high"}.get(state)
        # Enter the new direction while the opposite episode still exists.
        for name in sorted(RULES, key=lambda name: name != preferred):
            condition = (PositioningRiskConditionV2 if self.full_semantics
                         else PositioningRiskConditionV1)
            rule = condition.model_validate(
                dict(scope_id="positioning:" + value["symbol"], rule_id=name))
            plan_id = await retry_initial_begin(
                lambda checkpoint, active_rule=rule: self.monitor.ensure_plan(
                    active_rule, writer=_writer(checkpoint)
                ),
                window=window,
                sleep=self.sleep,
            )
            claim = await retry_initial_begin(
                lambda checkpoint, active_plan_id=plan_id: self.monitor.claim(
                    active_plan_id, writer=_writer(checkpoint)
                ),
                window=window,
                sleep=self.sleep,
            )
            if claim is None:
                continue
            sample = _risk_input(value, rule, claim)
            count += int(
                await retry_initial_begin(
                    lambda checkpoint, active_claim=claim, active_sample=sample: (
                        self.monitor.complete(
                            active_claim, active_sample, writer=_writer(checkpoint)
                        )
                    ),
                    window=window,
                    sleep=self.sleep,
                    lease_expires_at=claim.as_of + timedelta(seconds=self.monitor.lease_seconds),
                )
            )
        with self.database.session() as session:
            alerts = (
                session.query(RiskAlertRecord)
                .filter_by(scope_id="positioning:" + value["symbol"])
                .order_by(RiskAlertRecord.created_at.desc())
                .limit(20)
                .all()
            )
            value["alerts"] = [_alert_view(row) for row in alerts]
        return count

    def _collection_due(self) -> datetime | None:
        previous = self.store.record()
        if previous is None:
            return None
        started = datetime.fromisoformat(previous.get("collection_started_at", previous["as_of"]))
        now = self.clock()
        if started > now or datetime.fromisoformat(previous["as_of"]) > now:
            raise ValueError("positioning_clock_regressed")
        return started + timedelta(seconds=300)

    def collection_delay(self) -> float:
        due = self._collection_due()
        return max(0.0, (due - self.clock()).total_seconds()) if due else 0.0

    async def _wait_due(self, target: datetime | None) -> None:
        if target is None:
            return
        before = self.clock()
        after, gaps, waits = await wait_until_clock(
            target, clock=self.clock, sleep=self.sleep, max_wait_seconds=300
        )
        if gaps or after < target:
            raise PositioningClockDueError(
                target=target, before=before, after=after, gaps=gaps, waits=waits
            )

    async def scheduled_tick(self) -> int:
        await self._wait_due(self._collection_due())
        return await self.tick()

    async def _wait_plans(self) -> None:
        with self.database.session() as session:
            due = [
                as_utc(row.next_due_at)
                for row in session.query(RiskMonitorPlanRecord)
                .filter(
                    RiskMonitorPlanRecord.rule_version.like(
                        "positioning.%.v2" if self.full_semantics else "positioning.%"),
                    RiskMonitorPlanRecord.scope_id.in_(
                        ["positioning:" + symbol for symbol in SYMBOLS]
                    ),
                    RiskMonitorPlanRecord.state.in_(["active", "degraded"]),
                )
                .all()
            ]
        await self._wait_due(max(due) if due else None)

    async def tick(self) -> int:
        async with self.lock:
            now = self.clock()
            monotonic_started = self.monotonic()
            due = self._collection_due()
            if due is not None and now < due:
                return 0
            window = CollectionWriteWindow(
                now, monotonic_started=monotonic_started, clock=self.clock, monotonic=self.monotonic
            )
            rows = [await self._sample(symbol) for symbol in SYMBOLS]
            await self._wait_plans()
            count = 0
            for value in rows:
                count += await self._evaluate(value, window)
            self.store.save(
                rows, as_of=self.clock(), model=self.model_info(), collection_started_at=now
            )
            return count
