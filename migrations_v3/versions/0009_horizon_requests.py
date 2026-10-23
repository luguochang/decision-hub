"""扩展队列期限 CHECK，原请求和不可变规则全部保留。"""

from alembic import op

revision: str = "v3_horizon_requests_009"
down_revision: str | None = "v3_reports_008"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


def upgrade() -> None:
    op.execute("""CREATE TABLE research_requests_horizons (
        request_id TEXT NOT NULL PRIMARY KEY,
        symbol TEXT NOT NULL CHECK (symbol IN ('BTC-USDT-PERP', 'ETH-USDT-PERP')),
        horizon TEXT NOT NULL CHECK (horizon IN ('4h', '24h', '72h')),
        status TEXT NOT NULL CHECK (status IN ('queued', 'active', 'waiting', 'settled')),
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        error_code TEXT, error_reason TEXT
    )""")
    op.execute("""INSERT INTO research_requests_horizons
        (request_id,symbol,horizon,status,created_at,updated_at,error_code,error_reason)
        SELECT request_id,symbol,horizon,status,created_at,updated_at,error_code,error_reason
        FROM research_requests""")
    op.execute("DROP TABLE research_requests")
    op.execute("ALTER TABLE research_requests_horizons RENAME TO research_requests")
    op.execute("""CREATE TRIGGER research_requests_reject_duplicate
        BEFORE INSERT ON research_requests
        WHEN EXISTS (SELECT 1 FROM research_requests WHERE request_id=NEW.request_id)
        BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""")
    op.execute("""CREATE TRIGGER research_requests_freeze_inputs
        BEFORE UPDATE ON research_requests
        WHEN NEW.request_id IS NOT OLD.request_id OR NEW.symbol IS NOT OLD.symbol
            OR NEW.horizon IS NOT OLD.horizon OR NEW.created_at IS NOT OLD.created_at
        BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""")
    op.execute("""CREATE TRIGGER research_requests_reject_delete
        BEFORE DELETE ON research_requests
        BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""")


def downgrade() -> None:
    raise RuntimeError("不能缩窄已持久化研究的期限；回滚代码时保留扩展队列表。")
