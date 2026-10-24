"""只保存动作意图与ACK事实；不发送通知，也不自动重发未知发送。"""

import json
import sqlite3
from datetime import datetime
from typing import TYPE_CHECKING

from packages.core_v3.monitoring.models import (
    MonitorModel,
    MonitorRevision,
    NotificationTarget,
    digest,
    uuid_text,
)
from packages.core_v3.monitoring.persistence import connection, decoded, encoded, invalid, mismatch
from packages.core_v3.monitoring.records import (
    EMPTY_HASH,
    ActionEvent,
    ActionState,
    MonitorAction,
    MonitorTrigger,
)

if TYPE_CHECKING:
    from packages.core_v3.monitoring.storage import MonitorStore


def stamp(value: datetime) -> str:
    return MonitorModel.utc_clock(value).isoformat().replace("+00:00", "Z")


def insert_event(db: sqlite3.Connection, body: dict[str, object]) -> ActionEvent:
    event = ActionEvent.model_validate_json(json.dumps({**body, "entry_hash": digest(body)}))
    raw, hashed = encoded(event)
    db.execute(
        "INSERT INTO monitor_outbox_events VALUES (?,?,?,?,?,?)",
        (event.action_id, event.sequence, event.state, event.owner, raw, hashed),
    )
    return event


def actions_for_trigger(
    db: sqlite3.Connection, revision: MonitorRevision, trigger: MonitorTrigger
) -> None:
    spec = revision.spec
    targets: list[tuple[str, NotificationTarget | None]] = [
        ("notification", target) for target in spec.notifications
    ]
    if spec.create_followup:
        targets.append(("followup", None))
    for kind, target in targets:
        body = {
            "trigger_id": trigger.trigger_id,
            "monitor_id": revision.monitor_id,
            "revision": revision.revision,
            "kind": kind,
            "symbol": spec.symbol,
            "horizon": spec.horizon,
            "request_id": trigger.followup_request_id if kind == "followup" else None,
            "target": None if target is None else target.model_dump(mode="json"),
            "source_report_id": None
            if spec.source_report is None
            else spec.source_report.report_id,
        }
        action = MonitorAction.model_validate_json(
            json.dumps({**body, "action_id": "action-" + digest(body)})
        )
        raw, hashed = encoded(action)
        db.execute(
            "INSERT INTO monitor_outbox VALUES (?,?,?,?,?)",
            (action.action_id, trigger.trigger_id, kind, raw, hashed),
        )
        insert_event(
            db,
            {
                "action_id": action.action_id,
                "sequence": 0,
                "state": "pending",
                "owner": None,
                "recorded_at": stamp(trigger.created_at),
                "reason": None,
                "receipt_sha256": None,
                "previous_hash": EMPTY_HASH,
            },
        )


def read_events(store: "MonitorStore", action_id: str) -> tuple[ActionEvent, ...]:
    with connection(store.db_path) as db:
        rows = db.execute(
            "SELECT * FROM monitor_outbox_events WHERE action_id=? ORDER BY sequence", (action_id,)
        ).fetchall()
        result = tuple(decoded(ActionEvent, row) for row in rows)
    previous = EMPTY_HASH
    for index, item in enumerate(result):
        if item.sequence != index or item.previous_hash != previous:
            raise mismatch("monitor_action_chain_mismatch")
        previous = item.entry_hash
    return result


def pending_actions(store: "MonitorStore") -> tuple[MonitorAction, ...]:
    with connection(store.db_path) as db:
        rows = db.execute("""SELECT a.* FROM monitor_outbox a
            JOIN monitor_outbox_events e ON e.action_id=a.action_id
            WHERE e.sequence=(SELECT MAX(sequence) FROM monitor_outbox_events
                WHERE action_id=a.action_id)
            AND e.state='pending' ORDER BY a.action_id""").fetchall()
        return tuple(decoded(MonitorAction, row) for row in rows)


def _acknowledgement(
    store: "MonitorStore", db: sqlite3.Connection, action: MonitorAction, receipt: str | None
) -> None:
    if action.kind == "notification":
        if receipt is None:
            raise invalid("notification_ack_receipt_missing")
        from packages.core_v3.monitoring.notification_ack import verify_action_ack

        verify_action_ack(store, db, action, receipt)
        return
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='research_requests'"
    ).fetchone():
        raise invalid("followup_not_enqueued")
    row = db.execute(
        "SELECT request_id,symbol,horizon FROM research_requests WHERE request_id=?",
        (action.request_id,),
    ).fetchone()
    if row is None or tuple(row) != (action.request_id, action.symbol, action.horizon):
        raise invalid("followup_not_enqueued_or_conflicting")


def _transition(
    action: MonitorAction,
    current: ActionEvent,
    state: ActionState,
    owner: str | None,
) -> None:
    if current.state == "pending":
        valid = (state == "armed" and owner is not None) or (
            state == "blocked_config" and owner is None
        )
    else:
        valid = current.state == "armed" and (
            (owner == current.owner and state in ("acknowledged", "failed", "unknown"))
            or (
                action.kind == "followup"
                and state == "armed"
                and owner is not None
                and owner != current.owner
            )
        )
    if not valid:
        raise invalid("monitor_action_transition_invalid")


def append_event(
    store: "MonitorStore",
    action_id: str,
    *,
    expected_seq: int,
    state: ActionState,
    owner: str | None,
    reason: str | None = None,
    receipt_sha256: str | None = None,
) -> ActionEvent:
    if type(expected_seq) is not int or expected_seq < 0:
        raise invalid("action_sequence_invalid")
    if owner is not None:
        uuid_text(owner)
    with connection(store.db_path, write=True) as db:
        row = db.execute("SELECT * FROM monitor_outbox WHERE action_id=?", (action_id,)).fetchone()
        if row is None:
            raise invalid("monitor_action_missing")
        action = decoded(MonitorAction, row)
        row = db.execute(
            "SELECT * FROM monitor_outbox_events WHERE action_id=? ORDER BY sequence DESC LIMIT 1",
            (action_id,),
        ).fetchone()
        if row is None:
            raise mismatch("monitor_action_history_missing")
        current = decoded(ActionEvent, row)
        if current.sequence != expected_seq:
            raise invalid("monitor_action_cas_conflict")
        _transition(action, current, state, owner)
        recorded = MonitorModel.utc_clock(store.clock())
        if recorded < current.recorded_at:
            raise invalid("monitor_action_clock_regressed")
        if state == "acknowledged":
            _acknowledgement(store, db, action, receipt_sha256)
        return insert_event(
            db,
            {
                "action_id": action_id,
                "sequence": expected_seq + 1,
                "state": state,
                "owner": owner,
                "recorded_at": stamp(recorded),
                "reason": reason,
                "receipt_sha256": receipt_sha256,
                "previous_hash": current.entry_hash,
            },
        )
