"""循环只读当前投影与相邻日志；历史完整链核验仍由read_logs提供。"""

import sqlite3
from datetime import datetime
from typing import TYPE_CHECKING

from packages.core_v3.monitoring.models import MonitorModel, MonitorView, uuid_text
from packages.core_v3.monitoring.persistence import connection, decoded, invalid, mismatch
from packages.core_v3.monitoring.records import (
    EMPTY_HASH,
    CheckCommit,
    ConditionLog,
    MonitorTrigger,
)
from packages.core_v3.monitoring.repository import load_view

if TYPE_CHECKING:
    from packages.core_v3.monitoring.storage import MonitorStore


def list_active(store: "MonitorStore") -> tuple[MonitorView, ...]:
    with connection(store.db_path) as db:
        ids = db.execute(
            "SELECT monitor_id FROM monitors WHERE status='active' ORDER BY created_at,monitor_id"
        ).fetchall()
        return tuple(view for row in ids if (view := load_view(db, row[0])) is not None)


def _verified_log(db: sqlite3.Connection, row: sqlite3.Row) -> ConditionLog:
    log = decoded(ConditionLog, row)
    if log.sequence == 0:
        previous_hash = EMPTY_HASH
    else:
        previous = db.execute(
            "SELECT * FROM condition_logs WHERE monitor_id=? AND sequence=?",
            (log.monitor_id, log.sequence - 1),
        ).fetchone()
        if previous is None:
            raise mismatch("condition_log_previous_missing")
        previous_hash = decoded(ConditionLog, previous).entry_hash
    if log.previous_hash != previous_hash:
        raise mismatch("condition_log_chain_mismatch")
    return log


def latest_log(store: "MonitorStore", monitor_id: str) -> ConditionLog | None:
    with connection(store.db_path) as db:
        row = db.execute(
            "SELECT * FROM condition_logs WHERE monitor_id=? ORDER BY sequence DESC LIMIT 1",
            (uuid_text(monitor_id),),
        ).fetchone()
        return None if row is None else _verified_log(db, row)


def get_check(
    store: "MonitorStore", monitor_id: str, revision: int, tick_at: datetime
) -> CheckCommit | None:
    if type(revision) is not int or revision < 1:
        raise invalid("monitor_revision_invalid")
    tick = MonitorModel.utc_clock(tick_at)
    if tick.second or tick.microsecond:
        raise invalid("monitor_tick_clock_invalid")
    with connection(store.db_path) as db:
        row = db.execute(
            "SELECT * FROM condition_logs WHERE monitor_id=? AND revision=? AND tick_at=?",
            (uuid_text(monitor_id), revision, tick.isoformat().replace("+00:00", "Z")),
        ).fetchone()
        if row is None:
            return None
        log = _verified_log(db, row)
        if log.evaluation.result != "match":
            return CheckCommit(log, None)
        row = db.execute(
            "SELECT * FROM monitor_triggers WHERE monitor_id=? AND revision=?",
            (monitor_id, revision),
        ).fetchone()
        if row is None:
            raise mismatch("monitor_trigger_log_mismatch")
        trigger = decoded(MonitorTrigger, row)
        if (trigger.log_sequence, trigger.log_entry_hash) != (log.sequence, log.entry_hash):
            raise mismatch("monitor_trigger_log_mismatch")
        return CheckCommit(log, trigger)
