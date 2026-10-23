"""隔离 PAPER 账户、不可变账本与持仓版本，不部署订单执行。"""

from alembic import op

revision: str = "v3_paper_accounts_013"
down_revision: str | None = "v3_horizon_requests_009"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None

STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS paper_accounts (
        account_id TEXT NOT NULL PRIMARY KEY,
        currency TEXT NOT NULL CHECK(currency='USDT'),
        initial_balance TEXT NOT NULL CHECK(initial_balance='10000'),
        created_at TEXT NOT NULL,
        creation_command_id TEXT NOT NULL UNIQUE,
        creation_payload_sha256 TEXT NOT NULL CHECK(length(creation_payload_sha256)=64)
    )""",
    """CREATE TABLE IF NOT EXISTS paper_ledger (
        account_id TEXT NOT NULL REFERENCES paper_accounts(account_id),
        sequence INTEGER NOT NULL CHECK(sequence>=0),
        operation_id TEXT NOT NULL UNIQUE,
        recorded_at TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256)=64),
        previous_hash TEXT NOT NULL CHECK(length(previous_hash)=64),
        entry_hash TEXT NOT NULL CHECK(length(entry_hash)=64),
        PRIMARY KEY(account_id,sequence)
    )""",
    """CREATE TABLE IF NOT EXISTS paper_positions (
        account_id TEXT NOT NULL,
        position_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version>=1),
        ledger_sequence INTEGER NOT NULL CHECK(ledger_sequence>=0),
        recorded_at TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256)=64),
        PRIMARY KEY(account_id,position_id,version),
        FOREIGN KEY(account_id,ledger_sequence) REFERENCES paper_ledger(account_id,sequence)
    )""",
    """CREATE TRIGGER IF NOT EXISTS paper_accounts_no_duplicate BEFORE INSERT ON paper_accounts
        WHEN EXISTS(SELECT 1 FROM paper_accounts WHERE account_id=NEW.account_id
                    OR creation_command_id=NEW.creation_command_id)
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_ledger_no_duplicate BEFORE INSERT ON paper_ledger
        WHEN EXISTS(SELECT 1 FROM paper_ledger WHERE operation_id=NEW.operation_id
                    OR (account_id=NEW.account_id AND sequence=NEW.sequence))
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_ledger_append_only BEFORE INSERT ON paper_ledger
        WHEN NEW.sequence != COALESCE((SELECT MAX(sequence)+1 FROM paper_ledger
             WHERE account_id=NEW.account_id),0)
          OR NEW.previous_hash != COALESCE((SELECT entry_hash FROM paper_ledger
             WHERE account_id=NEW.account_id ORDER BY sequence DESC LIMIT 1),
             'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855')
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_positions_no_duplicate BEFORE INSERT ON paper_positions
        WHEN EXISTS(SELECT 1 FROM paper_positions WHERE account_id=NEW.account_id
                    AND position_id=NEW.position_id AND version=NEW.version)
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_positions_append_only BEFORE INSERT ON paper_positions
        WHEN NEW.version != COALESCE((SELECT MAX(version)+1 FROM paper_positions
             WHERE account_id=NEW.account_id AND position_id=NEW.position_id),1)
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_accounts_no_update
        BEFORE UPDATE ON paper_accounts
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_accounts_no_delete
        BEFORE DELETE ON paper_accounts
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_ledger_no_update
        BEFORE UPDATE ON paper_ledger
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_ledger_no_delete
        BEFORE DELETE ON paper_ledger
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_positions_no_update
        BEFORE UPDATE ON paper_positions
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_positions_no_delete
        BEFORE DELETE ON paper_positions
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("PAPER 资金与持仓原件不可删除；回滚代码时保留三张表。")
