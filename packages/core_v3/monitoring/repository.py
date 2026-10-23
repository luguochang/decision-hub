"""重开时验证事实指纹和投影身份；不触发外部副作用。"""

import sqlite3

from packages.core_v3.monitoring.models import MonitorRevision, MonitorView
from packages.core_v3.monitoring.persistence import decoded, invalid, mismatch


def load_revision(db: sqlite3.Connection, monitor_id: str, revision: int) -> MonitorRevision | None:
    row = db.execute(
        "SELECT * FROM monitor_revisions WHERE monitor_id=? AND revision=?", (monitor_id, revision)
    ).fetchone()
    return None if row is None else decoded(MonitorRevision, row)


def load_view(db: sqlite3.Connection, monitor_id: str) -> MonitorView | None:
    row = db.execute("SELECT * FROM monitors WHERE monitor_id=?", (monitor_id,)).fetchone()
    if row is None:
        return None
    revision = load_revision(db, monitor_id, row["current_revision"])
    if revision is None or (revision.spec.symbol, revision.spec.horizon) != (
        row["symbol"],
        row["horizon"],
    ):
        raise mismatch("monitor_projection_identity")
    if row["generation"] < revision.generation or (row["status"] == "disabled") != (
        not revision.spec.enabled
    ):
        raise mismatch("monitor_projection_state")
    return MonitorView(revision=revision, generation=row["generation"], status=row["status"])


def check_coordinates(revision: int, generation: int) -> None:
    if type(revision) is not int or type(generation) is not int or min(revision, generation) < 0:
        raise invalid("monitor_cas_coordinates_invalid")


def check_current(
    db: sqlite3.Connection,
    monitor_id: str,
    revision: int,
    generation: int,
) -> MonitorView:
    check_coordinates(revision, generation)
    view = load_view(db, monitor_id)
    if view is None or (view.revision.revision, view.generation) != (revision, generation):
        raise invalid("monitor_cas_conflict")
    return view


def command_result(
    db: sqlite3.Connection,
    command_id: str,
    fingerprint: str,
) -> MonitorRevision | None:
    row = db.execute("SELECT * FROM monitor_revisions WHERE command_id=?", (command_id,)).fetchone()
    if row is None:
        return None
    result = decoded(MonitorRevision, row)
    if result.command_sha256 != fingerprint:
        raise invalid("monitor_command_conflict")
    return result
