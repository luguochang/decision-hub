"""不可变报告candidate与真实终态分离，行存在不代表已发布。"""

from alembic import op

revision: str = "v3_reports_008"
down_revision: str | None = "v3_research_requests_007"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


def upgrade() -> None:
    op.execute("""CREATE TABLE IF NOT EXISTS reports (
        report_id TEXT PRIMARY KEY NOT NULL,
        run_id TEXT UNIQUE NOT NULL REFERENCES research_runs(run_id),
        business_sha256 TEXT UNIQUE NOT NULL CHECK
            (length(business_sha256)=64 AND business_sha256 NOT GLOB '*[^0-9a-f]*'),
        identity_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        snapshot_sha256 TEXT NOT NULL CHECK
            (length(snapshot_sha256)=64 AND snapshot_sha256 NOT GLOB '*[^0-9a-f]*'),
        file_sha256 TEXT NOT NULL CHECK
            (length(file_sha256)=64 AND file_sha256 NOT GLOB '*[^0-9a-f]*'),
        byte_length INTEGER NOT NULL CHECK(byte_length>0)
    )""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS reports_reject_duplicate BEFORE INSERT ON reports
        WHEN EXISTS (SELECT 1 FROM reports WHERE report_id=NEW.report_id OR run_id=NEW.run_id
            OR business_sha256=NEW.business_sha256)
        BEGIN SELECT RAISE(ABORT, 'feature_immutable_violation'); END""")
    for operation in ("UPDATE", "DELETE"):
        op.execute(f"""CREATE TRIGGER IF NOT EXISTS reports_reject_{operation.lower()}
            BEFORE {operation} ON reports
            BEGIN SELECT RAISE(ABORT, 'feature_immutable_violation'); END""")


def downgrade() -> None:
    raise RuntimeError("报告原件不可删除；回滚代码时保留 reports 表。")
