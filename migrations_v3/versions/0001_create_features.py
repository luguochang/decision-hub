"""建立 v3 的冻结特征表；不修改旧库或既有特征内容。"""

from alembic import op

revision: str = "v3_features_001"
down_revision: str | None = None
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


def upgrade() -> None:
    op.execute("""CREATE TABLE IF NOT EXISTS features (
        feature_type TEXT NOT NULL,
        symbol TEXT NOT NULL,
        known_at TEXT NOT NULL,
        data_json TEXT NOT NULL,
        source_id TEXT NOT NULL,
        PRIMARY KEY (feature_type, symbol, known_at, source_id)
    )""")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_features_symbol_known_at_type "
        "ON features (symbol, known_at, feature_type)"
    )
    op.execute("""CREATE TRIGGER IF NOT EXISTS features_reject_duplicate
    BEFORE INSERT ON features
    WHEN EXISTS (
        SELECT 1 FROM features WHERE feature_type = NEW.feature_type
        AND symbol = NEW.symbol AND known_at = NEW.known_at AND source_id = NEW.source_id
    ) BEGIN
        SELECT RAISE(ABORT, 'feature_immutable_violation');
    END""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS features_reject_update
    BEFORE UPDATE ON features BEGIN
        SELECT RAISE(ABORT, 'feature_immutable_violation');
    END""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS features_reject_delete
    BEFORE DELETE ON features BEGIN
        SELECT RAISE(ABORT, 'feature_immutable_violation');
    END""")


def downgrade() -> None:
    raise RuntimeError("特征原件不可删除；回滚代码时保留 v3 特征表。")
