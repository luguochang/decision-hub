"""不可变监控修订、条件事实、单次触发和动作意图；私有准备尚未激活。"""

from alembic import op

revision: str = "v3_monitors_012"
down_revision: str | None = "v3_horizon_requests_009"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None

TABLES = (
    """CREATE TABLE IF NOT EXISTS monitors (
        monitor_id TEXT PRIMARY KEY NOT NULL, symbol TEXT NOT NULL, horizon TEXT NOT NULL,
        current_revision INTEGER NOT NULL CHECK(current_revision>=1),
        generation INTEGER NOT NULL CHECK(generation>=1),
        status TEXT NOT NULL CHECK(status IN ('active','disabled','triggered','expired')),
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS monitor_revisions (
        monitor_id TEXT NOT NULL REFERENCES monitors(monitor_id),
        revision INTEGER NOT NULL CHECK(revision>=1), command_id TEXT NOT NULL UNIQUE,
        command_sha256 TEXT NOT NULL, body_json TEXT NOT NULL, body_sha256 TEXT NOT NULL,
        PRIMARY KEY(monitor_id,revision)
    )""",
    """CREATE TABLE IF NOT EXISTS condition_logs (
        monitor_id TEXT NOT NULL REFERENCES monitors(monitor_id),
        sequence INTEGER NOT NULL CHECK(sequence>=0), revision INTEGER NOT NULL,
        tick_at TEXT NOT NULL, input_sha256 TEXT NOT NULL, body_json TEXT NOT NULL,
        body_sha256 TEXT NOT NULL, PRIMARY KEY(monitor_id,sequence),
        UNIQUE(monitor_id,revision,tick_at),
        FOREIGN KEY(monitor_id,revision) REFERENCES monitor_revisions(monitor_id,revision)
    )""",
    """CREATE TABLE IF NOT EXISTS monitor_triggers (
        trigger_id TEXT PRIMARY KEY NOT NULL, monitor_id TEXT NOT NULL,
        revision INTEGER NOT NULL, log_sequence INTEGER NOT NULL,
        body_json TEXT NOT NULL, body_sha256 TEXT NOT NULL,
        UNIQUE(monitor_id,revision),
        FOREIGN KEY(monitor_id,log_sequence) REFERENCES condition_logs(monitor_id,sequence)
    )""",
    """CREATE TABLE IF NOT EXISTS monitor_outbox (
        action_id TEXT PRIMARY KEY NOT NULL,
        trigger_id TEXT NOT NULL REFERENCES monitor_triggers(trigger_id),
        kind TEXT NOT NULL CHECK(kind IN ('notification','followup')),
        body_json TEXT NOT NULL, body_sha256 TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS monitor_outbox_events (
        action_id TEXT NOT NULL REFERENCES monitor_outbox(action_id),
        sequence INTEGER NOT NULL CHECK(sequence>=0), state TEXT NOT NULL, owner TEXT,
        body_json TEXT NOT NULL, body_sha256 TEXT NOT NULL,
        PRIMARY KEY(action_id,sequence)
    )""",
)

_IMMUTABLE_KEYS = {
    "monitor_revisions": (
        "monitor_id=NEW.monitor_id AND revision=NEW.revision OR command_id=NEW.command_id"
    ),
    "condition_logs": (
        "monitor_id=NEW.monitor_id AND (sequence=NEW.sequence "
        "OR (revision=NEW.revision AND tick_at=NEW.tick_at))"
    ),
    "monitor_triggers": (
        "trigger_id=NEW.trigger_id OR (monitor_id=NEW.monitor_id AND revision=NEW.revision)"
    ),
    "monitor_outbox": "action_id=NEW.action_id",
    "monitor_outbox_events": "action_id=NEW.action_id AND sequence=NEW.sequence",
}

TRIGGERS = (
    *(
        f"""CREATE TRIGGER IF NOT EXISTS {table}_reject_{operation.lower()}
        BEFORE {operation} ON {table}
        BEGIN SELECT RAISE(ABORT,'feature_immutable_violation'); END"""
        for table in _IMMUTABLE_KEYS
        for operation in ("UPDATE", "DELETE")
    ),
    *(
        f"""CREATE TRIGGER IF NOT EXISTS {table}_reject_duplicate BEFORE INSERT ON {table}
        WHEN EXISTS(SELECT 1 FROM {table} WHERE {predicate})
        BEGIN SELECT RAISE(ABORT,'feature_immutable_violation'); END"""
        for table, predicate in _IMMUTABLE_KEYS.items()
    ),
    """CREATE TRIGGER IF NOT EXISTS monitors_reject_duplicate BEFORE INSERT ON monitors
    WHEN EXISTS(SELECT 1 FROM monitors WHERE monitor_id=NEW.monitor_id)
    BEGIN SELECT RAISE(ABORT,'feature_immutable_violation'); END""",
    """CREATE TRIGGER IF NOT EXISTS monitors_reject_delete BEFORE DELETE ON monitors
    BEGIN SELECT RAISE(ABORT,'feature_immutable_violation'); END""",
    """CREATE TRIGGER IF NOT EXISTS monitors_projection_guard BEFORE UPDATE ON monitors
    WHEN NEW.monitor_id IS NOT OLD.monitor_id OR NEW.symbol IS NOT OLD.symbol
        OR NEW.horizon IS NOT OLD.horizon OR NEW.created_at IS NOT OLD.created_at
        OR NEW.generation!=OLD.generation+1
        OR NEW.current_revision NOT IN (OLD.current_revision,OLD.current_revision+1)
    BEGIN SELECT RAISE(ABORT,'stage_transition_invalid'); END""",
)

SCHEMA_STATEMENTS = (
    *TABLES,
    *TRIGGERS,
    "CREATE INDEX IF NOT EXISTS ix_monitors_status ON monitors(status,monitor_id)",
    "CREATE INDEX IF NOT EXISTS ix_monitor_outbox_trigger ON monitor_outbox(trigger_id)",
)


def upgrade() -> None:
    for statement in SCHEMA_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("监控审计事实不可删除；回滚软件时保留追加表。")
