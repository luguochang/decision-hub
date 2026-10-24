"""独立通知意图及追加状态；不改既有监控事实。"""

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
