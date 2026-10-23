"""记录阶段 execute/resume attempt，完成与研究流转共享事务。"""

from alembic import op

revision: str = "v3_stage_attempts_004"
down_revision: str | None = "v3_research_runs_003"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


def upgrade() -> None:
    op.execute("""CREATE TABLE IF NOT EXISTS research_stage_attempts (
        attempt_id TEXT PRIMARY KEY NOT NULL,
        run_id TEXT NOT NULL REFERENCES research_runs(run_id),
        stage TEXT NOT NULL CHECK (stage IN (
            'prepare','evidence','forecast','plan','review','publish')),
        mode TEXT NOT NULL CHECK (mode IN ('execute','resume')),
        status TEXT NOT NULL CHECK (status IN (
            'executing','completed','failed','cancelled','superseded')),
        previous_attempt_id TEXT REFERENCES research_stage_attempts(attempt_id),
        started_at TEXT NOT NULL,
        finished_at TEXT,
        error_code TEXT
    )""")
    op.execute("""CREATE UNIQUE INDEX IF NOT EXISTS research_one_active_attempt
        ON research_stage_attempts(run_id) WHERE status = 'executing'""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS research_attempts_reject_duplicate
    BEFORE INSERT ON research_stage_attempts
    WHEN EXISTS (SELECT 1 FROM research_stage_attempts WHERE attempt_id = NEW.attempt_id)
    BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS research_attempts_freeze_identity
    BEFORE UPDATE ON research_stage_attempts
    WHEN NEW.attempt_id IS NOT OLD.attempt_id OR NEW.run_id IS NOT OLD.run_id
        OR NEW.stage IS NOT OLD.stage OR NEW.mode IS NOT OLD.mode
        OR NEW.previous_attempt_id IS NOT OLD.previous_attempt_id
        OR NEW.started_at IS NOT OLD.started_at OR OLD.status != 'executing'
    BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS research_attempts_reject_delete
    BEFORE DELETE ON research_stage_attempts
    BEGIN SELECT RAISE(ABORT, 'stage_transition_invalid'); END""")


def downgrade() -> None:
    raise RuntimeError("阶段执行记录不可删除；回滚代码时保留 research_stage_attempts 表。")
