"""原件引用、追加检查与触发事务；评估结果由外部T502计算器提供。"""

import json
import sqlite3
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import NAMESPACE_URL, uuid5

from packages.core_v3.monitoring.models import (
    MonitorModel,
    MonitorRevision,
    PlanInvalidationCondition,
    PlanTrigger,
    digest,
    uuid_text,
)
from packages.core_v3.monitoring.outbox import actions_for_trigger, stamp
from packages.core_v3.monitoring.persistence import connection, decoded, encoded, invalid, mismatch
from packages.core_v3.monitoring.records import (
    EMPTY_HASH,
    CheckCommit,
    ConditionEvaluation,
    ConditionLog,
    MonitorTrigger,
)
from packages.core_v3.monitoring.repository import check_coordinates, check_current

if TYPE_CHECKING:
    from packages.core_v3.monitoring.storage import MonitorStore


def _trigger(db: sqlite3.Connection, monitor_id: str, revision: int) -> MonitorTrigger | None:
    row = db.execute(
        "SELECT * FROM monitor_triggers WHERE monitor_id=? AND revision=?", (monitor_id, revision)
    ).fetchone()
    return None if row is None else decoded(MonitorTrigger, row)


def _duplicate(
    db: sqlite3.Connection, monitor_id: str, revision: int, tick_at: str, fingerprint: str
) -> CheckCommit | None:
    row = db.execute(
        "SELECT * FROM condition_logs WHERE monitor_id=? AND revision=? AND tick_at=?",
        (monitor_id, revision, tick_at),
    ).fetchone()
    if row is None:
        return None
    if row["input_sha256"] != fingerprint:
        raise mismatch("monitor_tick_conflict")
    log = decoded(ConditionLog, row)
    trigger = _trigger(db, monitor_id, revision)
    if log.evaluation.result != "match":
        if trigger is not None and trigger.log_sequence == log.sequence:
            raise mismatch("monitor_trigger_log_mismatch")
        return CheckCommit(log, None)
    if trigger is None or (trigger.log_sequence, trigger.log_entry_hash) != (
        log.sequence,
        log.entry_hash,
    ):
        raise mismatch("monitor_trigger_log_mismatch")
    return CheckCommit(log, trigger)


def _references(store: "MonitorStore", evaluation: ConditionEvaluation) -> None:
    for reference in evaluation.observations:
        actual = store.artifacts.get_observation(reference.observation_id)
        if actual is None or (actual.source_id, actual.known_at, actual.content_sha256) != (
            reference.source_id,
            reference.known_at,
            reference.content_sha256,
        ):
            raise mismatch("monitor_observation_mismatch")
        store.artifacts.read(actual.content_sha256)


def _append_log(
    db: sqlite3.Connection,
    monitor_id: str,
    revision: int,
    tick_at: str,
    evaluation: ConditionEvaluation,
    fingerprint: str,
) -> ConditionLog:
    row = db.execute(
        "SELECT * FROM condition_logs WHERE monitor_id=? ORDER BY sequence DESC LIMIT 1",
        (monitor_id,),
    ).fetchone()
    previous = None if row is None else decoded(ConditionLog, row)
    if previous is not None and (
        MonitorModel.utc_clock(datetime.fromisoformat(tick_at)) <= previous.tick_at
        or evaluation.checked_at < previous.evaluation.checked_at
    ):
        raise invalid("monitor_check_clock_regressed")
    body = {
        "monitor_id": monitor_id,
        "sequence": 0 if previous is None else previous.sequence + 1,
        "revision": revision,
        "tick_at": tick_at,
        "evaluation": evaluation.model_dump(mode="json"),
        "previous_hash": EMPTY_HASH if previous is None else previous.entry_hash,
    }
    log = ConditionLog.model_validate_json(json.dumps({**body, "entry_hash": digest(body)}))
    raw, hashed = encoded(log)
    db.execute(
        "INSERT INTO condition_logs VALUES (?,?,?,?,?,?,?)",
        (monitor_id, log.sequence, revision, tick_at, fingerprint, raw, hashed),
    )
    return log


def _new_trigger(
    db: sqlite3.Connection, revision: MonitorRevision, log: ConditionLog
) -> MonitorTrigger:
    trigger_id = "trigger-" + digest(
        {
            "monitor_id": revision.monitor_id,
            "revision": revision.revision,
            "definition": revision.definition_sha256,
        }
    )
    trigger = MonitorTrigger(
        trigger_id=trigger_id,
        monitor_id=revision.monitor_id,
        revision=revision.revision,
        definition_sha256=revision.definition_sha256,
        log_sequence=log.sequence,
        log_entry_hash=log.entry_hash,
        created_at=log.evaluation.checked_at,
        followup_request_id=str(uuid5(NAMESPACE_URL, "decision-hub:monitor-followup:" + trigger_id))
        if revision.spec.create_followup
        else None,
    )
    raw, hashed = encoded(trigger)
    db.execute(
        "INSERT INTO monitor_triggers VALUES (?,?,?,?,?,?)",
        (
            trigger.trigger_id,
            trigger.monitor_id,
            trigger.revision,
            trigger.log_sequence,
            raw,
            hashed,
        ),
    )
    actions_for_trigger(db, revision, trigger)
    return trigger


def _effective(revision: MonitorRevision, evaluation: ConditionEvaluation) -> None:
    if evaluation.checked_at < revision.created_at:
        raise invalid("monitor_check_before_revision")
    if revision.spec.condition.kind == "event_phase" and evaluation.result not in (
        "unknown",
        "expired",
    ):
        raise invalid("event_source_not_connected")
    expiry = revision.spec.expires_at
    condition = revision.spec.condition
    if isinstance(condition, (PlanTrigger, PlanInvalidationCondition)):
        plan_expiry = (
            condition.trigger.expires_at
            if isinstance(condition, PlanTrigger)
            else condition.invalidation.expires_at
        )
        expiry = plan_expiry if expiry is None else min(expiry, plan_expiry)
    if evaluation.result == "expired":
        if expiry is None or evaluation.checked_at < expiry:
            raise invalid("monitor_expiry_not_reached")
        return
    if evaluation.result == "match" and expiry is not None and evaluation.checked_at >= expiry:
        raise invalid("monitor_expired_cannot_trigger")
    if evaluation.result != "match":
        return
    if revision.spec.condition.kind == "price_crossing":
        observations = evaluation.observations
        if (
            len(observations) < 2
            or any(
                a.event_at >= b.event_at
                for a, b in zip(observations, observations[1:], strict=False)
            )
            or observations[0].known_at < revision.created_at
        ):
            raise invalid("crossing_requires_two_effective_observations")
    elif revision.spec.condition.kind != "time_reached" and not evaluation.observations:
        raise invalid("monitor_match_requires_observation")


def record_check(
    store: "MonitorStore",
    monitor_id: str,
    *,
    revision: int,
    generation: int,
    tick_at: datetime,
    evaluation: ConditionEvaluation,
) -> CheckCommit:
    check_coordinates(revision, generation)
    uuid_text(monitor_id)
    evaluation = ConditionEvaluation.model_validate(
        evaluation.model_dump(mode="python", warnings="error")
    )
    tick = MonitorModel.utc_clock(tick_at)
    if (
        tick.second
        or tick.microsecond
        or evaluation.checked_at < tick
        or evaluation.checked_at > MonitorModel.utc_clock(store.clock())
    ):
        raise invalid("monitor_tick_clock_invalid")
    text = stamp(tick)
    fingerprint = digest(
        {"revision": revision, "tick_at": text, "evaluation": evaluation.model_dump(mode="json")}
    )
    with connection(store.db_path) as db:
        duplicate = _duplicate(db, monitor_id, revision, text, fingerprint)
    if duplicate is not None:
        return duplicate
    _references(store, evaluation)
    view = store.get(monitor_id)
    if view is None:
        raise invalid("monitor_missing")
    if evaluation.result == "match":
        store.validate_source(view.revision.spec)
    with connection(store.db_path, write=True) as db:
        duplicate = _duplicate(db, monitor_id, revision, text, fingerprint)
        if duplicate is not None:
            return duplicate
        current = check_current(db, monitor_id, revision, generation)
        if current.status != "active":
            raise invalid("monitor_not_active")
        _effective(current.revision, evaluation)
        log = _append_log(db, monitor_id, revision, text, evaluation, fingerprint)
        trigger = _new_trigger(db, current.revision, log) if evaluation.result == "match" else None
        status = (
            "triggered"
            if trigger is not None
            else "expired"
            if evaluation.result == "expired"
            else "active"
        )
        db.execute(
            "UPDATE monitors SET generation=generation+1,status=? "
            "WHERE monitor_id=? AND generation=?",
            (status, monitor_id, generation),
        )
        return CheckCommit(log, trigger)


def read_logs(store: "MonitorStore", monitor_id: str) -> tuple[ConditionLog, ...]:
    with connection(store.db_path) as db:
        rows = db.execute(
            "SELECT * FROM condition_logs WHERE monitor_id=? ORDER BY sequence",
            (uuid_text(monitor_id),),
        ).fetchall()
        result = tuple(decoded(ConditionLog, row) for row in rows)
    previous = EMPTY_HASH
    for index, log in enumerate(result):
        if log.sequence != index or log.previous_hash != previous:
            raise mismatch("condition_log_chain_mismatch")
        previous = log.entry_hash
    return result
