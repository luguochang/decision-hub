"""内容哈希去重原件，分别冻结每次来源观察。"""

from alembic import op

revision: str = "v3_artifacts_005"
down_revision: str | None = "v3_stage_attempts_004"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


def upgrade() -> None:
    op.execute("""CREATE TABLE IF NOT EXISTS artifacts (
        content_sha256 TEXT PRIMARY KEY NOT NULL
            CHECK (length(content_sha256) = 64 AND content_sha256 NOT GLOB '*[^0-9a-f]*'),
        byte_length INTEGER NOT NULL CHECK (byte_length >= 0),
        created_at TEXT NOT NULL
    )""")
    op.execute("""CREATE TABLE IF NOT EXISTS artifact_observations (
        observation_id TEXT PRIMARY KEY NOT NULL
            CHECK (length(observation_id) = 64 AND observation_id NOT GLOB '*[^0-9a-f]*'),
        content_sha256 TEXT NOT NULL REFERENCES artifacts(content_sha256),
        source_id TEXT NOT NULL,
        source_uri TEXT NOT NULL,
        known_at TEXT NOT NULL,
        media_type TEXT NOT NULL
    )""")
    for table, key in (
        ("artifacts", "content_sha256"),
        ("artifact_observations", "observation_id"),
    ):
        op.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_reject_duplicate
            BEFORE INSERT ON {table}
            WHEN EXISTS (SELECT 1 FROM {table} WHERE {key} = NEW.{key})
            BEGIN SELECT RAISE(ABORT, 'feature_immutable_violation'); END""")
        for operation in ("UPDATE", "DELETE"):
            op.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_reject_{operation.lower()}
                BEFORE {operation} ON {table}
                BEGIN SELECT RAISE(ABORT, 'feature_immutable_violation'); END""")


def downgrade() -> None:
    raise RuntimeError("不可删除已归档原件和来源观察；回滚代码时保留表与原件。")
