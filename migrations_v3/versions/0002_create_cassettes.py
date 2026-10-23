"""建立追加式 cassette 元数据；内容原件位于独立目录。"""

from alembic import op

revision: str = "v3_cassettes_002"
down_revision: str | None = "v3_features_001"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


def upgrade() -> None:
    op.execute("""CREATE TABLE IF NOT EXISTS cassettes (
        cassette_id TEXT NOT NULL,
        sequence INTEGER NOT NULL CHECK (sequence >= 0),
        request_fingerprint TEXT NOT NULL CHECK (length(request_fingerprint) = 64),
        content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (cassette_id, sequence)
    )""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS cassettes_reject_duplicate
    BEFORE INSERT ON cassettes
    WHEN EXISTS (
        SELECT 1 FROM cassettes WHERE cassette_id = NEW.cassette_id AND sequence = NEW.sequence
    ) BEGIN
        SELECT RAISE(ABORT, 'replay_mismatch');
    END""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS cassettes_reject_update
    BEFORE UPDATE ON cassettes BEGIN
        SELECT RAISE(ABORT, 'replay_mismatch');
    END""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS cassettes_reject_delete
    BEFORE DELETE ON cassettes BEGIN
        SELECT RAISE(ABORT, 'replay_mismatch');
    END""")


def downgrade() -> None:
    raise RuntimeError("录制原件不可删除；回滚代码时保留 v3 cassettes 表。")
