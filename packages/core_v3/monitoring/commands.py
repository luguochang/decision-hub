"""幂等命令生成不可变版本，短事务内用generation保护投影。"""

import sqlite3
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from packages.core_v3.monitoring.models import (
    MonitorModel,
    MonitorRevision,
    MonitorSpec,
    digest,
    uuid_text,
)
from packages.core_v3.monitoring.persistence import connection, encoded, invalid
from packages.core_v3.monitoring.repository import (
    check_coordinates,
    check_current,
    command_result,
    load_view,
)

if TYPE_CHECKING:
    from packages.core_v3.monitoring.storage import MonitorStore


def _revision(
    db: sqlite3.Connection,
    monitor_id: str,
    spec: MonitorSpec,
    command_id: str,
    fingerprint: str,
    operation: Literal["create", "revise", "disable"],
    revision: int,
    generation: int,
    created: datetime,
) -> MonitorRevision:
    if operation != "create":
        previous = load_view(db, monitor_id)
        if previous is None or created < previous.revision.created_at:
            raise invalid("monitor_revision_clock_regressed")
    result = MonitorRevision(
        monitor_id=monitor_id,
        revision=revision + 1,
        generation=generation + 1,
        command_id=command_id,
        command_sha256=fingerprint,
        definition_sha256=digest(spec.model_dump(mode="json")),
        created_at=created,
        operation=operation,
        spec=spec,
    )
    body, hashed = encoded(result)
    db.execute(
        "INSERT INTO monitor_revisions VALUES (?,?,?,?,?,?)",
        (monitor_id, result.revision, command_id, fingerprint, body, hashed),
    )
    if operation != "create":
        db.execute(
            "UPDATE monitors SET current_revision=?,generation=?,status=? WHERE monitor_id=?",
            (
                result.revision,
                result.generation,
                "active" if spec.enabled else "disabled",
                monitor_id,
            ),
        )
    return result


def _prepare_projection(
    db: sqlite3.Connection,
    monitor_id: str,
    spec: MonitorSpec,
    operation: str,
    revision: int,
    generation: int,
    created: datetime,
) -> None:
    if operation == "create":
        if load_view(db, monitor_id) is not None:
            raise invalid("monitor_already_exists")
        db.execute(
            "INSERT INTO monitors VALUES (?,?,?,?,?,?,?)",
            (
                monitor_id,
                spec.symbol,
                spec.horizon,
                1,
                1,
                "active" if spec.enabled else "disabled",
                created.isoformat(),
            ),
        )
    else:
        current = check_current(db, monitor_id, revision, generation)
        if (spec.symbol, spec.horizon) != (
            current.revision.spec.symbol,
            current.revision.spec.horizon,
        ):
            raise invalid("monitor_identity_cannot_change")


def apply_command(
    store: "MonitorStore",
    monitor_id: str,
    raw: MonitorSpec,
    command_id: str,
    operation: Literal["create", "revise"],
    revision: int,
    generation: int,
) -> MonitorRevision:
    check_coordinates(revision, generation)
    uuid_text(monitor_id)
    uuid_text(command_id)
    spec = MonitorSpec.model_validate(raw.model_dump(mode="python", warnings="error"))
    fingerprint = digest(
        {
            "monitor_id": monitor_id,
            "operation": operation,
            "spec": spec.model_dump(mode="json"),
            "revision": revision,
            "generation": generation,
        }
    )
    with connection(store.db_path) as db:
        previous = command_result(db, command_id, fingerprint)
    if previous is not None:
        return previous
    store.validate_source(spec)
    with connection(store.db_path, write=True) as db:
        previous = command_result(db, command_id, fingerprint)
        if previous is not None:
            return previous
        created = MonitorModel.utc_clock(store.clock())
        _prepare_projection(db, monitor_id, spec, operation, revision, generation, created)
        return _revision(
            db, monitor_id, spec, command_id, fingerprint, operation, revision, generation, created
        )


def disable(
    store: "MonitorStore",
    monitor_id: str,
    *,
    expected_revision: int,
    expected_generation: int,
    command_id: str,
) -> MonitorRevision:
    check_coordinates(expected_revision, expected_generation)
    uuid_text(monitor_id)
    uuid_text(command_id)
    fingerprint = digest(
        {
            "monitor_id": monitor_id,
            "operation": "disable",
            "revision": expected_revision,
            "generation": expected_generation,
        }
    )
    with connection(store.db_path, write=True) as db:
        previous = command_result(db, command_id, fingerprint)
        if previous is not None:
            return previous
        current = check_current(db, monitor_id, expected_revision, expected_generation)
        return _revision(
            db,
            monitor_id,
            current.revision.spec.model_copy(update={"enabled": False}),
            command_id,
            fingerprint,
            "disable",
            expected_revision,
            expected_generation,
            MonitorModel.utc_clock(store.clock()),
        )
