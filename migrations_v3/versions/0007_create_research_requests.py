"""创建受理队列；冻结客户端提交身份与参数，保留调度状态。"""

from alembic import op

revision: str = "v3_research_requests_007"
down_revision: str | None = "v3_session_logs_006"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


def upgrade() -> None:
    op.execute("""CREATE TABLE IF NOT EXISTS research_requests (
        request_id TEXT NOT NULL PRIMARY KEY,
        symbol TEXT NOT NULL CHECK (symbol IN ('BTC-USDT-PERP', 'ETH-USDT-PERP')),
        horizon TEXT NOT NULL CHECK (horizon = '4h'),
        status TEXT NOT NULL CHECK (status IN ('queued', 'active', 'waiting', 'settled')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        error_code TEXT,
        error_reason TEXT
    )""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS research_requests_reject_duplicate
        BEFORE INSERT ON research_requests
        WHEN EXISTS (SELECT 1 FROM research_requests WHERE request_id = NEW.request_id)
        BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS research_requests_freeze_inputs
        BEFORE UPDATE ON research_requests
        WHEN NEW.request_id IS NOT OLD.request_id OR NEW.symbol IS NOT OLD.symbol
            OR NEW.horizon IS NOT OLD.horizon OR NEW.created_at IS NOT OLD.created_at
        BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS research_requests_reject_delete
        BEFORE DELETE ON research_requests
        BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""")


def downgrade() -> None:
    raise RuntimeError("研究受理记录不可删除；回滚代码时保留 research_requests 表。")
