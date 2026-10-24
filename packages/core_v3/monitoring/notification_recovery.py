"""仅对账持久armed及已存应答，不接触发送器或更换通知ID。"""

from typing import TYPE_CHECKING

from packages.core_v3.monitoring.notification_facts import append_fact, check_profile, read_facts
from packages.core_v3.monitoring.notification_models import NotificationIntent
from packages.core_v3.monitoring.notification_receipts import TransportReceipt, verify_receipt
from packages.core_v3.monitoring.outbox import insert_event, stamp
from packages.core_v3.monitoring.persistence import connection, decoded, invalid, mismatch
from packages.core_v3.monitoring.records import ActionEvent, ObservationReference

if TYPE_CHECKING:
    from packages.core_v3.monitoring.notification_storage import NotificationStore


def _original(
    store: "NotificationStore", intent: NotificationIntent
) -> ObservationReference | None:
    with connection(store.db_path) as db:
        rows = db.execute(
            "SELECT observation_id FROM artifact_observations WHERE source_id=? "
            "ORDER BY known_at,observation_id",
            ("notification:transport:" + intent.notification_id,),
        ).fetchall()
    found: dict[str, ObservationReference] = {}
    for row in rows:
        original = store.monitors.artifacts.get_observation(row[0])
        if original is None:
            raise mismatch("notification_receipt_missing")
        receipt = TransportReceipt.model_validate_json(
            store.monitors.artifacts.read(original.content_sha256)
        )
        reference = ObservationReference.from_observation(original, event_at=receipt.observed_at)
        verify_receipt(store.monitors.artifacts, intent, reference)
        found.setdefault(original.content_sha256, reference)
    if len(found) > 1:
        raise mismatch("notification_receipt_ambiguous")
    return next(iter(found.values()), None)


def _unknown(store: "NotificationStore", intent: NotificationIntent) -> None:
    with connection(store.db_path, write=True) as db:
        row = db.execute(
            "SELECT * FROM monitor_outbox_events WHERE action_id=? ORDER BY sequence DESC LIMIT 1",
            (intent.action.action_id,),
        ).fetchone()
        if row is None:
            raise mismatch("notification_action_missing")
        action = decoded(ActionEvent, row)
        facts = read_facts(db, intent.notification_id)
        if action.state != "armed" or facts[-1].state != "armed":
            raise invalid("notification_recovery_cas_conflict")
        now = store.monitors.clock()
        append_fact(db, intent, "unknown", now, owner=action.owner, reason="armed_outcome_unknown")
        insert_event(
            db,
            {
                "action_id": intent.action.action_id,
                "sequence": action.sequence + 1,
                "state": "unknown",
                "owner": action.owner,
                "recorded_at": stamp(now),
                "reason": "armed_outcome_unknown",
                "receipt_sha256": None,
                "previous_hash": action.entry_hash,
            },
        )


def recover_all(store: "NotificationStore", limit: int) -> None:
    with connection(store.db_path) as db:
        rows = db.execute(
            """SELECT n.notification_id FROM notification_intents n
            JOIN monitor_outbox_events e ON e.action_id=n.action_id
            WHERE e.state='armed' AND e.sequence=(SELECT MAX(sequence) FROM monitor_outbox_events
                WHERE action_id=n.action_id) ORDER BY n.notification_id LIMIT ?""",
            (limit,),
        ).fetchall()
    for row in rows:
        intent = store.get(row[0])
        if intent is None:
            raise mismatch("notification_intent_missing")
        facts = store.facts(intent.notification_id)
        if facts[-1].state == "armed":
            reference = _original(store, intent)
            if reference is None:
                _unknown(store, intent)
                continue
            receipt = verify_receipt(store.monitors.artifacts, intent, reference)
            check_profile(intent, receipt.profile, facts)
            with connection(store.db_path, write=True) as db:
                if read_facts(db, intent.notification_id) != facts:
                    raise invalid("notification_recovery_cas_conflict")
                fact = append_fact(
                    db,
                    intent,
                    receipt.state,
                    store.monitors.clock(),
                    profile=receipt.profile,
                    owner=facts[-1].owner,
                    reason=receipt.reason,
                    receipt=reference,
                )
        else:
            fact = facts[-1]
        store.settle(intent, fact)
