"""通知事实只追加；prepared/blocked可补配置，armed之后不能再次发送。"""

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from packages.core_v3.monitoring.models import digest, uuid_text
from packages.core_v3.monitoring.notification_config import NotificationProfile
from packages.core_v3.monitoring.notification_models import (
    NotificationFact,
    NotificationIntent,
    NotificationState,
)
from packages.core_v3.monitoring.persistence import connection, decoded, encoded, invalid, mismatch
from packages.core_v3.monitoring.records import EMPTY_HASH, ActionEvent, ObservationReference


def read_facts(db: sqlite3.Connection, notification_id: str) -> tuple[NotificationFact, ...]:
    rows = db.execute(
        "SELECT * FROM notification_facts WHERE notification_id=? ORDER BY sequence",
        (uuid_text(notification_id),),
    ).fetchall()
    result = tuple(decoded(NotificationFact, row) for row in rows)
    previous = EMPTY_HASH
    for index, fact in enumerate(result):
        if (
            fact.sequence != index
            or fact.previous_hash != previous
            or fact.notification_id != notification_id
        ):
            raise mismatch("notification_fact_chain_mismatch")
        previous = fact.entry_hash
    return result


def check_profile(
    intent: NotificationIntent, profile: NotificationProfile, facts: tuple[NotificationFact, ...]
) -> None:
    if intent.action.target != profile.target:
        raise mismatch("notification_profile_identity_mismatch")
    if any(
        (fact.profile_sha256 is not None and fact.profile_sha256 != profile.sha256)
        or (
            fact.destination_sha256 is not None
            and fact.destination_sha256 != profile.destination_sha256
        )
        for fact in facts
    ):
        raise mismatch("notification_profile_changed")


def receipt_arm(
    database: Path,
    intent: NotificationIntent,
    profile: NotificationProfile,
    reference: ObservationReference,
    observed_at: datetime,
) -> NotificationFact:
    with connection(database) as db:
        facts = read_facts(db, intent.notification_id)
        row = db.execute(
            "SELECT * FROM monitor_outbox_events WHERE action_id=? AND state='armed' "
            "ORDER BY sequence DESC LIMIT 1",
            (intent.action.action_id,),
        ).fetchone()
    arms = [fact for fact in facts if fact.state == "armed"]
    if len(arms) != 1 or row is None:
        raise mismatch("notification_receipt_without_armed_fact")
    arm = arms[0]
    action = decoded(ActionEvent, row)
    check_profile(intent, profile, facts)
    if (
        arm.owner is None
        or action.owner != arm.owner
        or action.recorded_at != arm.observed_at
        or not arm.observed_at <= observed_at <= reference.known_at
    ):
        raise mismatch("notification_receipt_before_armed_or_owner_mismatch")
    for fact in facts:
        if fact.receipt is not None and fact.receipt.observation_id == reference.observation_id:
            if (
                fact.owner != arm.owner
                or fact.sequence <= arm.sequence
                or fact.observed_at < reference.known_at
            ):
                raise mismatch("notification_receipt_fact_clock_or_owner_mismatch")
    return arm


def append_fact(
    db: sqlite3.Connection,
    intent: NotificationIntent,
    state: NotificationState,
    now: datetime,
    *,
    profile: NotificationProfile | None = None,
    owner: str | None = None,
    reason: str | None = None,
    receipt: ObservationReference | None = None,
) -> NotificationFact:
    previous = read_facts(db, intent.notification_id)
    if previous and now < previous[-1].observed_at or now < intent.prepared_at:
        raise invalid("notification_clock_regressed")
    if owner is not None:
        uuid_text(owner)
    if profile is not None:
        check_profile(intent, profile, previous)
    body = {
        "notification_id": intent.notification_id,
        "sequence": len(previous),
        "state": state,
        "observed_at": now.isoformat().replace("+00:00", "Z"),
        "profile_sha256": None if profile is None else profile.sha256,
        "destination_sha256": None if profile is None else profile.destination_sha256,
        "owner": owner,
        "reason": reason,
        "receipt": None if receipt is None else receipt.model_dump(mode="json"),
        "previous_hash": EMPTY_HASH if not previous else previous[-1].entry_hash,
    }
    fact = NotificationFact.model_validate_json(json.dumps({**body, "entry_hash": digest(body)}))
    raw, hashed = encoded(fact)
    db.execute(
        "INSERT INTO notification_facts VALUES (?,?,?,?,?)",
        (intent.notification_id, fact.sequence, state, raw, hashed),
    )
    return fact
