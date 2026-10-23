"""意图和状态在同一事务追加；任何 armed 祖先都禁止建立新代次。"""

import hashlib
import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import cast

from packages.core_v3.events.models import EMPTY_HASH
from packages.core_v3.events.proof import mismatch
from packages.core_v3.events.read import decoded
from packages.core_v3.events.storage import connect
from packages.core_v3.events.trigger_models import (
    EventResearchIntent,
    EventSinkReceipt,
    EventTriggerRecord,
    EventTriggerState,
    TriggerStatus,
)
from packages.core_v3.feature_store.consensus_models import canonical

TABLE_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS event_trigger_intents (
        trigger_id TEXT NOT NULL, generation INTEGER NOT NULL CHECK(generation>=1),
        payload_json TEXT NOT NULL,payload_sha256 TEXT NOT NULL,
        PRIMARY KEY(trigger_id,generation)
    )""",
    """CREATE TABLE IF NOT EXISTS event_trigger_states (
trigger_id TEXT NOT NULL,sequence INTEGER NOT NULL CHECK(sequence>=0),
generation INTEGER NOT NULL,status TEXT NOT NULL,recorded_at TEXT NOT NULL,
previous_hash TEXT NOT NULL,state_hash TEXT NOT NULL UNIQUE,
payload_json TEXT NOT NULL,payload_sha256 TEXT NOT NULL,
PRIMARY KEY(trigger_id,sequence),
FOREIGN KEY(trigger_id,generation) REFERENCES
event_trigger_intents(trigger_id,generation)
)""",
)
GUARDS = tuple(
    f"""CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} BEFORE {operation} ON {table}
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END"""
    for table in ("event_trigger_intents", "event_trigger_states")
    for operation in ("UPDATE", "DELETE")
)
INSERT_GUARDS = (
    """CREATE TRIGGER IF NOT EXISTS event_trigger_intents_no_duplicate BEFORE INSERT ON
event_trigger_intents
WHEN EXISTS(SELECT 1 FROM event_trigger_intents WHERE trigger_id=NEW.trigger_id AND
generation=NEW.generation)
BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS event_trigger_states_no_duplicate BEFORE INSERT ON
event_trigger_states
WHEN EXISTS(SELECT 1 FROM event_trigger_states WHERE (trigger_id=NEW.trigger_id AND
sequence=NEW.sequence)
OR state_hash=NEW.state_hash)
BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS event_trigger_states_append_only BEFORE INSERT ON
event_trigger_states
WHEN NEW.sequence != COALESCE((SELECT MAX(sequence)+1 FROM event_trigger_states
WHERE trigger_id=NEW.trigger_id),0)
BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
)
SCHEMA_STATEMENTS = TABLE_STATEMENTS + GUARDS + INSERT_GUARDS
_ALLOWED: dict[TriggerStatus, set[TriggerStatus]] = {
    "pending": {"armed", "superseded", "cancelled", "skipped_late"},
    "armed": {"unknown", "acknowledged"},
    "unknown": {"acknowledged"},
    "superseded": {"pending", "skipped_late"},
    "skipped_late": {"superseded"},
    "cancelled": {"superseded"},
    "acknowledged": set(),
}


class TriggerStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        with closing(connect(path)) as db, db:
            for statement in SCHEMA_STATEMENTS:
                db.execute(statement)

    @contextmanager
    def locked(self) -> Generator[sqlite3.Connection]:
        with closing(connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def history(self, trigger_id: str) -> tuple[EventTriggerRecord, ...]:
        with closing(connect(self.path)) as db, db:
            db.execute("BEGIN")
            return history(db, trigger_id)

    def all_history(self) -> tuple[EventTriggerRecord, ...]:
        with closing(connect(self.path)) as db, db:
            db.execute("BEGIN")
            identities = cast(
                list[tuple[str]],
                db.execute(
                    "SELECT DISTINCT trigger_id FROM event_trigger_intents ORDER BY trigger_id"
                ).fetchall(),
            )
            return tuple(record for (identity,) in identities for record in history(db, identity))


def history(db: sqlite3.Connection, trigger_id: str) -> tuple[EventTriggerRecord, ...]:
    intent_rows = cast(
        list[tuple[int, str, str]],
        db.execute(
            """SELECT generation,payload_json,payload_sha256 FROM event_trigger_intents WHERE
trigger_id=? ORDER BY generation""",
            (trigger_id,),
        ).fetchall(),
    )
    intents = {
        generation: decoded(EventResearchIntent, raw, sha) for generation, raw, sha in intent_rows
    }
    rows = cast(
        list[tuple[int, int, str, str, str, str, str, str]],
        db.execute(
            """SELECT
sequence,generation,status,recorded_at,previous_hash,state_hash,payload_json,payload_sha256 """
            "FROM event_trigger_states WHERE trigger_id=? ORDER BY sequence",
            (trigger_id,),
        ).fetchall(),
    )
    result: list[EventTriggerRecord] = []
    previous, used = EMPTY_HASH, set[int]()
    for index, (sequence, generation, status, recorded, prior, state_hash, raw, sha) in enumerate(
        rows
    ):
        state = decoded(EventTriggerState, raw, sha)
        intent = intents.get(generation)
        if (
            intent is None
            or intent.trigger_id != trigger_id
            or (sequence, generation, status, recorded, prior, state_hash)
            != (
                state.sequence,
                state.generation,
                state.status,
                state.recorded_at.isoformat(),
                state.previous_hash,
                state.state_hash,
            )
            or sequence != index
            or prior != previous
            or state.trigger_id != trigger_id
            or state.input_sha256 != intent.input_sha256
        ):
            raise mismatch("event_trigger_history_invalid")
        _transition(result, intent, state.status, state.recorded_at)
        _receipt(intent, state.status, state.receipt)
        result.append(EventTriggerRecord(intent=intent, state=state))
        previous = state.state_hash
        used.add(generation)
    if used != set(intents):
        raise mismatch("event_trigger_orphan_intent")
    return tuple(result)


def _transition(
    prior: list[EventTriggerRecord] | tuple[EventTriggerRecord, ...],
    intent: EventResearchIntent,
    status: TriggerStatus,
    now: datetime,
) -> None:
    if not prior:
        if intent.generation != 1 or status not in {"pending", "skipped_late"}:
            raise mismatch("event_trigger_initial_state_invalid")
        return
    last = prior[-1]
    if now < last.state.recorded_at or status not in _ALLOWED[last.state.status]:
        raise mismatch("event_trigger_state_transition_invalid")
    if intent.generation == last.intent.generation:
        if intent != last.intent:
            raise mismatch("event_trigger_payload_changed")
    elif (
        intent.generation != last.intent.generation + 1
        or last.state.status != "superseded"
        or any(r.state.status in {"armed", "unknown", "acknowledged"} for r in prior)
        or intent.policy != last.intent.policy
    ):
        raise mismatch("event_trigger_generation_rejected")


def _receipt(
    intent: EventResearchIntent, status: TriggerStatus, receipt: EventSinkReceipt | None
) -> None:
    if status == "acknowledged":
        if receipt != EventSinkReceipt(
            request_id=intent.request_id, input_sha256=intent.input_sha256
        ):
            raise mismatch("event_sink_receipt_invalid")
    elif receipt is not None:
        raise mismatch("event_sink_unexpected_receipt")


def append(
    db: sqlite3.Connection,
    intent: EventResearchIntent,
    status: TriggerStatus,
    now: datetime,
    *,
    receipt: EventSinkReceipt | None = None,
    reason: str | None = None,
) -> EventTriggerRecord:
    checked = EventResearchIntent.model_validate(intent.model_dump(mode="python", warnings="error"))
    prior = history(db, checked.trigger_id)
    _transition(prior, checked, status, now)
    _receipt(checked, status, receipt)
    if not prior or prior[-1].intent.generation != checked.generation:
        raw = canonical(checked.model_dump(mode="json")).decode()
        db.execute(
            "INSERT INTO event_trigger_intents VALUES (?,?,?,?)",
            (
                checked.trigger_id,
                checked.generation,
                raw,
                hashlib.sha256(raw.encode()).hexdigest(),
            ),
        )
    state = EventTriggerState(
        sequence=len(prior),
        generation=checked.generation,
        trigger_id=checked.trigger_id,
        input_sha256=checked.input_sha256,
        status=status,
        recorded_at=now,
        previous_hash=EMPTY_HASH if not prior else prior[-1].state.state_hash,
        receipt=receipt,
        reason=reason,
    )
    raw = canonical(state.model_dump(mode="json")).decode()
    db.execute(
        "INSERT INTO event_trigger_states VALUES (?,?,?,?,?,?,?,?,?)",
        (
            checked.trigger_id,
            state.sequence,
            state.generation,
            state.status,
            state.recorded_at.isoformat(),
            state.previous_hash,
            state.state_hash,
            raw,
            hashlib.sha256(raw.encode()).hexdigest(),
        ),
    )
    return EventTriggerRecord(intent=checked, state=state)
