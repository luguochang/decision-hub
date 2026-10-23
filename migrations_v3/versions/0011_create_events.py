"""私有官方日历、不可变版本和事件研究意图；不接入普通研究队列。"""

from alembic import op

revision: str = "v3_events_011"
down_revision: str | None = "v3_horizon_requests_009"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


STATEMENTS = (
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
    """CREATE TRIGGER IF NOT EXISTS calendar_fetches_no_update
        BEFORE UPDATE ON calendar_fetches
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS calendar_fetches_no_delete
        BEFORE DELETE ON calendar_fetches
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS events_no_update
        BEFORE UPDATE ON events
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS events_no_delete
        BEFORE DELETE ON events
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS event_observations_no_update
        BEFORE UPDATE ON event_observations
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS event_observations_no_delete
        BEFORE DELETE ON event_observations
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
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
    """CREATE TRIGGER IF NOT EXISTS event_trigger_intents_no_update BEFORE UPDATE ON
event_trigger_intents
BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS event_trigger_intents_no_delete BEFORE DELETE ON
event_trigger_intents
BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS event_trigger_states_no_update BEFORE UPDATE ON
event_trigger_states
BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS event_trigger_states_no_delete BEFORE DELETE ON
event_trigger_states
BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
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


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("不能删除官方事件、原观察或已派发意图；回滚代码时保留追加记录。")
