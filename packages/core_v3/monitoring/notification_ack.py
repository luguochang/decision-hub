"""新通知动作的ACK必须有同一通知的已验证正面回执。"""

import sqlite3
from typing import TYPE_CHECKING

from packages.core_v3.monitoring.notification_delivery import verify_notification_receipt
from packages.core_v3.monitoring.notification_facts import read_facts
from packages.core_v3.monitoring.notification_models import NotificationIntent
from packages.core_v3.monitoring.persistence import decoded, invalid, mismatch
from packages.core_v3.monitoring.records import MonitorAction

if TYPE_CHECKING:
    from packages.core_v3.monitoring.storage import MonitorStore


def verify_action_ack(
    store: "MonitorStore", db: sqlite3.Connection, action: MonitorAction, receipt_sha256: str
) -> None:
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='notification_intents'"
    ).fetchone():
        return
    row = db.execute(
        "SELECT * FROM notification_intents WHERE action_id=?", (action.action_id,)
    ).fetchone()
    if row is None:
        return  # T501既有事实不被重新解释；只有T503已准备的通知受新约束。
    intent = decoded(NotificationIntent, row)
    if intent.action != action:
        raise mismatch("notification_ack_action_mismatch")
    for fact in read_facts(db, intent.notification_id):
        if fact.state in ("receiver_confirmed", "transport_accepted") and fact.receipt is not None:
            if fact.receipt.content_sha256 != receipt_sha256:
                continue
            actual = verify_notification_receipt(store.artifacts, intent, fact.receipt)
            if actual.state != fact.state or actual.profile.sha256 != fact.profile_sha256:
                raise mismatch("notification_ack_fact_mismatch")
            return
    raise invalid("notification_ack_receipt_not_verified")
