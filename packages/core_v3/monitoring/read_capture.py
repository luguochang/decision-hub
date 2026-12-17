"""单一 SQLite 只读事务捕获前缀；不调用任何初始化器。"""

import json
import re
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from packages.core_v3.monitoring.models import MonitorRevision, MonitorView, digest
from packages.core_v3.monitoring.notification_facts import read_facts
from packages.core_v3.monitoring.notification_models import NotificationFact, NotificationIntent
from packages.core_v3.monitoring.persistence import decoded, mismatch
from packages.core_v3.monitoring.read_models import FollowupSummary
from packages.core_v3.monitoring.records import (
    EMPTY_HASH,
    ActionEvent,
    ConditionLog,
    MonitorAction,
    MonitorTrigger,
)
from packages.core_v3.monitoring.repository import load_revision, load_view
from packages.core_v3.research.state_machine import load_run


@contextmanager
def read_connection(path: Path) -> Generator[sqlite3.Connection]:
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        yield db
    finally:
        db.close()


def has_table(db: sqlite3.Connection, name: str) -> bool:
    return (
        db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
        is not None
    )


def logs(db: sqlite3.Connection, monitor_id: str) -> tuple[ConditionLog, ...]:
    rows = db.execute(
        "SELECT * FROM condition_logs WHERE monitor_id=? ORDER BY sequence", (monitor_id,)
    )
    result = tuple(decoded(ConditionLog, row) for row in rows)
    previous = EMPTY_HASH
    for sequence, log in enumerate(result):
        if (
            log.monitor_id != monitor_id
            or log.sequence != sequence
            or log.previous_hash != previous
        ):
            raise mismatch("condition_log_chain_mismatch")
        previous = log.entry_hash
    return result


def events(db: sqlite3.Connection, action_id: str) -> tuple[ActionEvent, ...]:
    rows = db.execute(
        "SELECT * FROM monitor_outbox_events WHERE action_id=? ORDER BY sequence", (action_id,)
    )
    result = tuple(decoded(ActionEvent, row) for row in rows)
    previous = EMPTY_HASH
    for sequence, event in enumerate(result):
        if (
            event.action_id != action_id
            or event.sequence != sequence
            or event.previous_hash != previous
        ):
            raise mismatch("monitor_action_chain_mismatch")
        previous = event.entry_hash
    if not result:
        raise mismatch("monitor_action_history_missing")
    return result


@dataclass(frozen=True)
class CapturedAction:
    action: MonitorAction
    revision: MonitorRevision
    trigger: MonitorTrigger
    log: ConditionLog
    events: tuple[ActionEvent, ...]
    intent: NotificationIntent | None
    facts: tuple[NotificationFact, ...]
    followup: FollowupSummary | None
    candidate_report_id: str | None


def capture_followup(
    db: sqlite3.Connection, action: MonitorAction
) -> tuple[FollowupSummary | None, str | None]:
    if action.kind != "followup":
        return None, None
    row = (
        None
        if not has_table(db, "research_requests")
        else db.execute(
            "SELECT * FROM research_requests WHERE request_id=?", (action.request_id,)
        ).fetchone()
    )
    body = {
        "request_id": action.request_id,
        "symbol": action.symbol,
        "horizon": action.horizon,
        "status": "not_enqueued" if row is None else row["status"],
    }
    if row is not None:
        if (row["request_id"], row["symbol"], row["horizon"]) != (
            action.request_id,
            action.symbol,
            action.horizon,
        ):
            raise mismatch("monitor_followup_request_mismatch")
        for key in ("created_at", "updated_at", "error_code", "error_reason"):
            body[key] = row[key]
        reason = body.get("error_reason")
        if isinstance(reason, str) and not re.fullmatch(r"[a-z0-9_]{1,80}", reason):
            body["error_reason"] = "request_error"
    run = (
        None
        if row is None or not has_table(db, "research_runs")
        else load_run(db, row["request_id"])
    )
    candidate = None
    if run is not None:
        if (run.run_id, run.symbol, run.horizon) != (
            action.request_id,
            action.symbol,
            action.horizon,
        ):
            raise mismatch("monitor_followup_run_mismatch")
        body.update(
            {
                "run_id": run.run_id,
                "state": run.state,
                "stage": run.stage,
                "as_of": run.as_of.isoformat(),
            }
        )
        report_id = run.checkpoint.get("report_id")
        candidate = report_id if isinstance(report_id, str) else None
    return FollowupSummary.model_validate_json(json.dumps(body)), candidate


def capture_actions(
    db: sqlite3.Connection, monitor_id: str, history: tuple[ConditionLog, ...]
) -> tuple[CapturedAction, ...]:
    rows = db.execute(
        "SELECT a.* FROM monitor_outbox a JOIN monitor_triggers t ON t.trigger_id=a.trigger_id "
        "WHERE t.monitor_id=? ORDER BY t.revision DESC,a.action_id LIMIT 50",
        (monitor_id,),
    ).fetchall()
    result: list[CapturedAction] = []
    for row in rows:
        action = decoded(MonitorAction, row)
        trigger_row = db.execute(
            "SELECT * FROM monitor_triggers WHERE trigger_id=?", (action.trigger_id,)
        ).fetchone()
        if trigger_row is None:
            raise mismatch("monitor_trigger_missing")
        trigger = decoded(MonitorTrigger, trigger_row)
        revision = load_revision(db, monitor_id, action.revision)
        log = next((item for item in history if item.sequence == trigger.log_sequence), None)
        if revision is None or log is None:
            raise mismatch("monitor_action_source_mismatch")
        check_action_parents(action, revision, trigger, log)
        intent_row = (
            None
            if not has_table(db, "notification_intents")
            else db.execute(
                "SELECT * FROM notification_intents WHERE action_id=?", (action.action_id,)
            ).fetchone()
        )
        intent = None if intent_row is None else decoded(NotificationIntent, intent_row)
        facts = () if intent is None else read_facts(db, intent.notification_id)
        followup, report_id = capture_followup(db, action)
        result.append(
            CapturedAction(
                action,
                revision,
                trigger,
                log,
                events(db, action.action_id),
                intent,
                facts,
                followup,
                report_id,
            )
        )
    return tuple(result)


def check_action_parents(
    action: MonitorAction,
    revision: MonitorRevision,
    trigger: MonitorTrigger,
    log: ConditionLog,
) -> None:
    check_trigger_parent(revision, trigger, log)
    source = revision.spec.source_report
    if (
        action.monitor_id,
        action.revision,
        action.symbol,
        action.horizon,
        action.source_report_id,
        trigger.monitor_id,
        trigger.revision,
        trigger.definition_sha256,
        log.monitor_id,
        log.revision,
        trigger.log_entry_hash,
        trigger.created_at,
        log.evaluation.result,
    ) != (
        revision.monitor_id,
        revision.revision,
        revision.spec.symbol,
        revision.spec.horizon,
        None if source is None else source.report_id,
        revision.monitor_id,
        revision.revision,
        revision.definition_sha256,
        revision.monitor_id,
        revision.revision,
        log.entry_hash,
        log.evaluation.checked_at,
        "match",
    ):
        raise mismatch("monitor_action_source_mismatch")
    if action.kind == "notification" and action.target not in revision.spec.notifications:
        raise mismatch("monitor_notification_target_mismatch")
    if action.kind == "followup" and (
        not revision.spec.create_followup or action.request_id != trigger.followup_request_id
    ):
        raise mismatch("monitor_followup_trigger_mismatch")


def check_trigger_parent(
    revision: MonitorRevision, trigger: MonitorTrigger, log: ConditionLog
) -> None:
    expected = "trigger-" + digest(
        {
            "monitor_id": revision.monitor_id,
            "revision": revision.revision,
            "definition": revision.definition_sha256,
        }
    )
    request_id = (
        str(uuid5(NAMESPACE_URL, "decision-hub:monitor-followup:" + expected))
        if revision.spec.create_followup
        else None
    )
    if (
        trigger.trigger_id,
        trigger.monitor_id,
        trigger.revision,
        trigger.definition_sha256,
        trigger.log_sequence,
        trigger.log_entry_hash,
        trigger.created_at,
        trigger.followup_request_id,
        log.monitor_id,
        log.revision,
        log.evaluation.result,
    ) != (
        expected,
        revision.monitor_id,
        revision.revision,
        revision.definition_sha256,
        log.sequence,
        log.entry_hash,
        log.evaluation.checked_at,
        request_id,
        revision.monitor_id,
        revision.revision,
        "match",
    ):
        raise mismatch("monitor_trigger_source_mismatch")


def capture_view(
    db: sqlite3.Connection, monitor_id: str
) -> tuple[MonitorView | None, tuple[ConditionLog, ...]]:
    view = load_view(db, monitor_id)
    return view, () if view is None else logs(db, monitor_id)
