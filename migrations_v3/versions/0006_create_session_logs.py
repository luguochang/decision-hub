"""创建仅追加会话日志，远端事件序号与本地哈希链序号分别保存。"""

from alembic import op

revision: str = "v3_session_logs_006"
down_revision: str | None = "v3_artifacts_005"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


def upgrade() -> None:
    op.execute("""CREATE TABLE IF NOT EXISTS session_log_entries (
        session_id TEXT NOT NULL,
        sequence INTEGER NOT NULL CHECK (sequence >= 0),
        event_seq INTEGER NOT NULL CHECK (event_seq >= 0),
        event_json TEXT NOT NULL,
        entry_hash TEXT NOT NULL CHECK (length(entry_hash) = 64),
        prefix_hash TEXT NOT NULL CHECK (length(prefix_hash) = 64),
        logged_at TEXT NOT NULL,
        PRIMARY KEY (session_id, sequence),
        UNIQUE (session_id, event_seq)
    )""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS session_log_entries_reject_duplicate
        BEFORE INSERT ON session_log_entries
        WHEN EXISTS (SELECT 1 FROM session_log_entries WHERE session_id = NEW.session_id
            AND (sequence = NEW.sequence OR event_seq = NEW.event_seq))
        BEGIN SELECT RAISE(ABORT, 'replay_mismatch'); END""")
    for operation in ("UPDATE", "DELETE"):
        op.execute(f"""CREATE TRIGGER IF NOT EXISTS session_log_entries_reject_{operation.lower()}
            BEFORE {operation} ON session_log_entries
            BEGIN SELECT RAISE(ABORT, 'replay_mismatch'); END""")


def downgrade() -> None:
    raise RuntimeError("会话日志不可删除；回滚代码时保留 session_log_entries 表。")
