"""建立研究生命周期、阶段检查点及冻结输入边界。"""

from alembic import op

revision: str = "v3_research_runs_003"
down_revision: str | None = "v3_cassettes_002"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


def upgrade() -> None:
    op.execute("""CREATE TABLE IF NOT EXISTS research_runs (
        run_id TEXT NOT NULL PRIMARY KEY,
        symbol TEXT NOT NULL CHECK (symbol IN ('BTC-USDT-PERP', 'ETH-USDT-PERP')),
        horizon TEXT NOT NULL CHECK (horizon IN ('4h', '24h', '72h')),
        as_of TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN (
            'idle', 'running', 'published', 'failed', 'cancelled')),
        stage TEXT CHECK (stage IN (
            'prepare', 'evidence', 'forecast', 'plan', 'review', 'publish', 'done', 'failed')),
        last_active_stage TEXT CHECK (last_active_stage IN (
            'prepare', 'evidence', 'forecast', 'plan', 'review', 'publish')),
        checkpoint_json TEXT NOT NULL,
        error_code TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        version INTEGER NOT NULL CHECK (version >= 0)
    )""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS research_runs_reject_duplicate
    BEFORE INSERT ON research_runs
    WHEN EXISTS (SELECT 1 FROM research_runs WHERE run_id = NEW.run_id)
    BEGIN
        SELECT RAISE(ABORT, 'stage_transition_invalid');
    END""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS research_runs_freeze_inputs
    BEFORE UPDATE ON research_runs
    WHEN NEW.run_id IS NOT OLD.run_id OR NEW.symbol IS NOT OLD.symbol
        OR NEW.horizon IS NOT OLD.horizon OR NEW.as_of IS NOT OLD.as_of
        OR NEW.created_at IS NOT OLD.created_at
    BEGIN
        SELECT RAISE(ABORT, 'stage_transition_invalid');
    END""")


def downgrade() -> None:
    raise RuntimeError("研究检查点不可删除；回滚代码时保留 v3 research_runs 表。")
