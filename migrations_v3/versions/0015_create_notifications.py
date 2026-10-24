"""独立通知意图与回执追加表；私有down由正式集成时串行正规化。"""

from alembic import op

revision: str = "v3_notifications_015"
down_revision: str | None = "v3_monitors_012"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None

TABLES = (
    """CREATE TABLE IF NOT EXISTS notification_intents (
        notification_id TEXT PRIMARY KEY NOT NULL,
        action_id TEXT NOT NULL UNIQUE REFERENCES monitor_outbox(action_id),
        body_json TEXT NOT NULL,body_sha256 TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS notification_facts (
        notification_id TEXT NOT NULL REFERENCES notification_intents(notification_id),
        sequence INTEGER NOT NULL,state TEXT NOT NULL,body_json TEXT NOT NULL,
        body_sha256 TEXT NOT NULL,PRIMARY KEY(notification_id,sequence))""",
)
KEYS = {
    "notification_intents": "notification_id=NEW.notification_id OR action_id=NEW.action_id",
    "notification_facts": "notification_id=NEW.notification_id AND sequence=NEW.sequence",
}
TRIGGERS = (
    *(
        f"""CREATE TRIGGER IF NOT EXISTS {table}_reject_{operation.lower()}
       BEFORE {operation} ON {table}
       BEGIN SELECT RAISE(ABORT,'feature_immutable_violation'); END"""
        for table in KEYS
        for operation in ("UPDATE", "DELETE")
    ),
    *(
        f"""CREATE TRIGGER IF NOT EXISTS {table}_reject_duplicate BEFORE INSERT ON {table}
       WHEN EXISTS(SELECT 1 FROM {table} WHERE {predicate})
       BEGIN SELECT RAISE(ABORT,'feature_immutable_violation'); END"""
        for table, predicate in KEYS.items()
    ),
)
SCHEMA_STATEMENTS = (*TABLES, *TRIGGERS)


def upgrade() -> None:
    for statement in SCHEMA_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("通知审计事实不可删除；回滚软件时保留追加表。")
