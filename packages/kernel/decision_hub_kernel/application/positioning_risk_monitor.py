"""Durable positioning claims and atomic protection alerts on the existing ledger."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..persistence.db import Database, as_utc, utcnow
from ..persistence.risk_records import (
    RiskAlertRecord,
    RiskConditionEvaluationRecord,
    RiskMonitorPlanRecord,
)
from ..ports.positioning_risk import PositioningRiskConditionV1, PositioningRiskInputV1
from ..ports.positioning_risk_v2 import PositioningRiskConditionV2, PositioningRiskInputV2
from ..ports.sources import make_notification_envelope
from .outbox import OutboxService
from .positioning_risk_rules import evaluate_positioning_condition, protection_message
from .positioning_risk_v2 import evaluate_full_condition, observation_alert
from .positioning_storage_retry import Writer, initial_writer_session
from .risk_monitor import canonical_json, content_hash

PREFIX = "positioning."
RiskCondition = PositioningRiskConditionV1 | PositioningRiskConditionV2
RiskInput = PositioningRiskInputV1 | PositioningRiskInputV2


def _rule_version(rule: RiskCondition) -> str:
    return (
        PREFIX + rule.rule_id + (".v2" if isinstance(rule, PositioningRiskConditionV2) else ".v1")
    )


def _parse_rule(raw: str) -> RiskCondition:
    if '"positioning-risk-condition.v2"' in raw:
        return PositioningRiskConditionV2.model_validate_json(raw)
    return PositioningRiskConditionV1.model_validate_json(raw)


def _plan_id(rule: RiskCondition) -> str:
    identity = [rule.scope_id, rule.rule_id]
    if isinstance(rule, PositioningRiskConditionV2):
        identity += [rule.schema_version, rule.feature_semantics]
    return "pplan_" + content_hash(identity)[:48]


def _evaluate(
    rule: RiskCondition, sample: RiskInput, now: datetime
) -> tuple[str, float | None, str | None]:
    if isinstance(rule, PositioningRiskConditionV2):
        if not isinstance(sample, PositioningRiskInputV2):
            return "error", None, "positioning_input_schema_mismatch"
        return evaluate_full_condition(rule, sample, now=now)
    if isinstance(sample, PositioningRiskInputV2):
        return "error", None, "positioning_input_schema_mismatch"
    return evaluate_positioning_condition(rule, sample, now=now)


def _writer(session: Session) -> None:
    if session.bind is not None and session.bind.dialect.name == "sqlite":
        session.execute(text("BEGIN IMMEDIATE"))


@dataclass(frozen=True)
class PositioningRiskClaim:
    plan_id: str
    rule: RiskCondition
    owner: str
    generation: int
    tick_at: datetime
    as_of: datetime


class PositioningRiskMonitorService:
    def __init__(
        self, database: Database, *, clock: Callable[[], datetime] = utcnow, lease_seconds: int = 90
    ) -> None:
        if lease_seconds < 1:
            raise ValueError("positioning_lease_invalid")
        self.database, self.clock, self.lease_seconds = database, clock, lease_seconds

    def ensure_plan(self, rule: RiskCondition, *, writer: Writer | None = None) -> str:
        raw = rule.model_dump(mode="json")
        digest = content_hash(raw)
        plan_id = _plan_id(rule)
        with initial_writer_session(self.database) as session:
            writer_time = (_writer if writer is None else writer)(session)
            now = self.clock() if writer_time is None else writer_time
            old = session.get(RiskMonitorPlanRecord, plan_id)
            if old is not None:
                if old.rule_hash != digest:
                    raise ValueError("positioning_plan_version_conflict")
                return plan_id
            session.add(
                RiskMonitorPlanRecord(
                    plan_id=plan_id,
                    scope_id=rule.scope_id,
                    rule_version=_rule_version(rule),
                    rule_json=canonical_json(raw),
                    rule_hash=digest,
                    state="active",
                    next_due_at=now,
                    lease_generation=0,
                    enter_streak=0,
                    exit_streak=0,
                    consecutive_errors=0,
                    created_at=now,
                    updated_at=now,
                )
            )
        return plan_id

    def claim(self, plan_id: str, *, writer: Writer | None = None) -> PositioningRiskClaim | None:
        with initial_writer_session(self.database) as session:
            writer_time = (_writer if writer is None else writer)(session)
            now = self.clock() if writer_time is None else writer_time
            row = session.get(RiskMonitorPlanRecord, plan_id)
            if (
                row is None
                or not row.rule_version.startswith(PREFIX)
                or row.state not in ("active", "degraded")
                or as_utc(row.next_due_at) > now
                or row.lease_expires_at is not None
                and as_utc(row.lease_expires_at) > now
                or row.expires_at is not None
                and as_utc(row.expires_at) <= now
            ):
                return None
            owner = uuid.uuid4().hex
            row.lease_owner = owner
            row.lease_generation += 1
            row.lease_expires_at = now + timedelta(seconds=self.lease_seconds)
            row.updated_at = now
            return PositioningRiskClaim(
                plan_id,
                _parse_rule(row.rule_json),
                owner,
                row.lease_generation,
                as_utc(row.next_due_at),
                now,
            )

    def _reversal(
        self, session: Session, claim: PositioningRiskClaim
    ) -> list[RiskMonitorPlanRecord]:
        opposite = {
            "crowding.long.high": "crowding.short.high",
            "crowding.short.high": "crowding.long.high",
        }.get(claim.rule.rule_id)
        if opposite is None:
            return []
        return list(
            session.query(RiskMonitorPlanRecord)
            .filter(
                RiskMonitorPlanRecord.scope_id == claim.rule.scope_id,
                RiskMonitorPlanRecord.rule_version
                == (
                    PREFIX
                    + opposite
                    + (".v2" if isinstance(claim.rule, PositioningRiskConditionV2) else ".v1")
                ),
                RiskMonitorPlanRecord.active_episode_id.is_not(None),
            )
            .all()
        )

    @staticmethod
    def _close(session: Session, row: RiskMonitorPlanRecord, now: datetime) -> None:
        if row.active_episode_id is not None:
            session.query(RiskAlertRecord).filter_by(episode_id=row.active_episode_id).update(
                {"closed_at": now}, synchronize_session=False
            )
            row.active_episode_id = None

    def _emit(
        self,
        session: Session,
        row: RiskMonitorPlanRecord,
        claim: PositioningRiskClaim,
        sample: RiskInput,
        evaluation_id: str,
        now: datetime,
    ) -> None:
        episode = "pep_" + content_hash([claim.plan_id, evaluation_id])[:48]
        alert_id = "palert_" + content_hash([episode])[:48]
        details = {}
        if isinstance(claim.rule, PositioningRiskConditionV2) and isinstance(
            sample, PositioningRiskInputV2
        ):
            details = observation_alert(claim.rule, sample)
            body = str(details["message"])
        else:
            assert isinstance(claim.rule, PositioningRiskConditionV1)
            assert isinstance(sample, PositioningRiskInputV1)
            body = protection_message(claim.rule, sample)
        payload = dict(
            schema_version="positioning-risk-alert.v1",
            alert_id=alert_id,
            condition=claim.rule.model_dump(mode="json"),
            input=sample.model_dump(mode="json"),
            message=body,
            alarm_kind="positioning_protection",
            prediction_hit=False,
            created_at=now.isoformat(),
        )
        payload.update(details)
        session.add(
            RiskAlertRecord(
                alert_id=alert_id,
                episode_id=episode,
                plan_id=row.plan_id,
                evaluation_id=evaluation_id,
                scope_id=row.scope_id,
                rule_version=row.rule_version,
                alarm_kind=payload["alarm_kind"],
                severity="high",
                observed_at=sample.data_as_of or sample.as_of,
                created_at=now,
                published_at=now,
                payload_json=canonical_json(payload),
                payload_hash=content_hash(payload),
            )
        )
        message = make_notification_envelope(
            subject_kind="risk_alert",
            subject_id=alert_id,
            channel="local",
            dedupe_key="positioning-alert:" + episode,
            subject="鎸佷粨缁撴瀯椋庨櫓鎻愰啋",
            body=body,
            created_at=now,
        )
        OutboxService(self.database).enqueue_subject(message, session=session)
        row.active_episode_id = episode

    def _transition(
        self,
        session: Session,
        row: RiskMonitorPlanRecord,
        claim: PositioningRiskClaim,
        sample: RiskInput,
        evaluation_id: str,
        truth: str,
        reason: str | None,
        now: datetime,
    ) -> None:
        bar_time = sample.as_of if claim.rule.rule_id == "data.stale" else sample.data_as_of
        new_bar = bar_time is not None and (
            row.last_data_as_of is None or bar_time > as_utc(row.last_data_as_of)
        )
        if (
            bar_time is not None
            and row.last_data_as_of is not None
            and (bar_time < as_utc(row.last_data_as_of))
        ):
            row.enter_streak = 0
            return
        if truth not in ("true", "false"):
            if reason != "positioning_hysteresis_hold":
                row.enter_streak = 0
            return
        if new_bar:
            row.enter_streak = row.enter_streak + 1 if truth == "true" else 0
            row.last_data_as_of = bar_time
        if truth == "false":
            self._close(session, row, now)
            return
        opposite = self._reversal(session, claim)
        if not new_bar or row.active_episode_id is not None:
            return
        if not opposite and row.enter_streak < claim.rule.confirmation_count:
            return
        latest = (
            session.query(RiskAlertRecord)
            .filter_by(plan_id=row.plan_id)
            .order_by(RiskAlertRecord.created_at.desc())
            .first()
        )
        if (
            not opposite
            and latest is not None
            and (now - as_utc(latest.created_at)).total_seconds() < claim.rule.cooldown_seconds
        ):
            return
        for other in opposite:
            self._close(session, other, now)
        self._emit(session, row, claim, sample, evaluation_id, now)

    def complete(
        self,
        claim: PositioningRiskClaim,
        sample: RiskInput,
        *,
        writer: Writer | None = None,
    ) -> bool:
        evaluation_id = "peval_" + content_hash([claim.plan_id, claim.tick_at.isoformat()])[:48]
        with initial_writer_session(self.database) as session:
            writer_time = (_writer if writer is None else writer)(session)
            now = self.clock() if writer_time is None else writer_time
            truth, value, reason = _evaluate(claim.rule, sample, now)
            if sample.as_of != claim.as_of:
                truth, value, reason = "error", None, "positioning_input_cutoff_mismatch"
            row = session.get(RiskMonitorPlanRecord, claim.plan_id)
            if (
                row is None
                or row.lease_owner != claim.owner
                or row.lease_generation != claim.generation
                or row.lease_expires_at is None
                or as_utc(row.lease_expires_at) <= now
                or row.state not in ("active", "degraded")
                or row.rule_hash != content_hash(claim.rule.model_dump(mode="json"))
                or row.expires_at is not None
                and as_utc(row.expires_at) <= now
            ):
                return False
            if (
                row.last_data_as_of is not None
                and sample.data_as_of is not None
                and (sample.data_as_of < as_utc(row.last_data_as_of))
            ):
                truth, value, reason = "unknown", None, "positioning_input_time_regressed"
            self._transition(session, row, claim, sample, evaluation_id, truth, reason, now)
            session.add(
                RiskConditionEvaluationRecord(
                    evaluation_id=evaluation_id,
                    plan_id=row.plan_id,
                    rule_version=row.rule_version,
                    tick_at=claim.tick_at,
                    evaluated_at=now,
                    truth_state=truth,
                    data_state="stale"
                    if reason == "positioning_sources_stale"
                    else ("fresh" if truth in ("true", "false") else "unknown"),
                    value_json=canonical_json(value),
                    reason=reason,
                    input_json=sample.model_dump_json(),
                    input_hash=sample.input_hash,
                    episode_id=row.active_episode_id,
                )
            )
            row.consecutive_errors = (
                row.consecutive_errors + 1 if truth in ("unknown", "error") else 0
            )
            row.state = "degraded" if row.consecutive_errors >= 2 else "active"
            row.last_truth, row.last_error_code, row.last_evaluated_at = truth, reason, now
            row.next_due_at = now + timedelta(seconds=claim.rule.evaluation_seconds)
            row.updated_at, row.lease_owner, row.lease_expires_at = now, None, None
        return True
