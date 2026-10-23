"""日历事实、版本和观察只允许追加；触发历史复用同一不可变边界。"""

TABLE_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS calendar_fetches (
        fetch_id TEXT PRIMARY KEY NOT NULL,
        source_id TEXT NOT NULL, received_at TEXT NOT NULL,
        payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS events (
        event_id TEXT NOT NULL, version INTEGER NOT NULL CHECK(version>=1),
        known_at TEXT NOT NULL, payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
        previous_hash TEXT NOT NULL, revision_hash TEXT NOT NULL UNIQUE,
        PRIMARY KEY(event_id,version)
    )""",
    """CREATE TABLE IF NOT EXISTS event_observations (
        event_id TEXT NOT NULL, sequence INTEGER NOT NULL CHECK(sequence>=0),
        version INTEGER NOT NULL, observation_id TEXT NOT NULL UNIQUE,
        fetch_id TEXT NOT NULL REFERENCES calendar_fetches(fetch_id),
        known_at TEXT NOT NULL, payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
        previous_hash TEXT NOT NULL, prefix_hash TEXT NOT NULL,
        PRIMARY KEY(event_id,sequence),
        FOREIGN KEY(event_id,version) REFERENCES events(event_id,version)
    )""",
)

INSERT_GUARDS = (
    """CREATE TRIGGER IF NOT EXISTS calendar_fetches_no_duplicate BEFORE INSERT ON
calendar_fetches
WHEN EXISTS(SELECT 1 FROM calendar_fetches WHERE fetch_id=NEW.fetch_id)
BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS events_no_duplicate BEFORE INSERT ON events
WHEN EXISTS(SELECT 1 FROM events WHERE (event_id=NEW.event_id AND
version=NEW.version)
OR revision_hash=NEW.revision_hash)
BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS events_append_only BEFORE INSERT ON events
WHEN NEW.version != COALESCE((SELECT MAX(version)+1 FROM events WHERE
event_id=NEW.event_id),1)
BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS event_observations_no_duplicate BEFORE INSERT ON
event_observations
WHEN EXISTS(SELECT 1 FROM event_observations WHERE observation_id=NEW.observation_id
OR (event_id=NEW.event_id AND sequence=NEW.sequence))
BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS event_observations_append_only BEFORE INSERT ON
event_observations
WHEN NEW.sequence != COALESCE((SELECT MAX(sequence)+1 FROM event_observations
WHERE event_id=NEW.event_id),0)
BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
)
FREEZE_GUARDS = tuple(
    f"""CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()}
        BEFORE {operation} ON {table}
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END"""
    for table in ("calendar_fetches", "events", "event_observations")
    for operation in ("UPDATE", "DELETE")
)
SCHEMA_STATEMENTS = TABLE_STATEMENTS + INSERT_GUARDS + FREEZE_GUARDS
