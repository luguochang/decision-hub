"""私有订单命令、成交、逐lot成本与状态事件，只追加不部署执行。"""

from alembic import op

revision: str = "v3_paper_orders_014"
down_revision: str | None = "v3_paper_accounts_013"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None

STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS paper_orders ( order_id TEXT PRIMARY KEY NOT NULL, account_id
        TEXT NOT NULL REFERENCES paper_accounts(account_id), command_id TEXT UNIQUE NOT NULL,
        command_sha256 TEXT NOT NULL, frozen_json TEXT NOT NULL, frozen_sha256 TEXT NOT NULL )""",
    """CREATE TABLE IF NOT EXISTS paper_order_events ( order_id TEXT NOT NULL REFERENCES
        paper_orders(order_id), sequence INTEGER NOT NULL CHECK(sequence>=0), operation_id TEXT
        UNIQUE NOT NULL, ledger_sequence INTEGER NOT NULL CHECK(ledger_sequence>=0), recorded_at
        TEXT NOT NULL, payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL, previous_hash
        TEXT NOT NULL, entry_hash TEXT NOT NULL, PRIMARY KEY(order_id,sequence) )""",
    """CREATE TRIGGER IF NOT EXISTS paper_orders_no_update BEFORE UPDATE ON paper_orders BEGIN
        SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_orders_no_delete BEFORE DELETE ON paper_orders BEGIN
        SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_order_events_no_update BEFORE UPDATE ON
        paper_order_events BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_order_events_no_delete BEFORE DELETE ON
        paper_order_events BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_orders_no_duplicate BEFORE INSERT ON paper_orders
        WHEN EXISTS(SELECT 1 FROM paper_orders WHERE order_id=NEW.order_id OR
        command_id=NEW.command_id) BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_order_events_no_duplicate BEFORE INSERT ON
        paper_order_events WHEN EXISTS(SELECT 1 FROM paper_order_events WHERE
        operation_id=NEW.operation_id OR (order_id=NEW.order_id AND sequence=NEW.sequence))
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_order_events_append_only BEFORE INSERT ON
        paper_order_events WHEN NEW.sequence!=COALESCE((SELECT MAX(sequence)+1 FROM
        paper_order_events WHERE order_id=NEW.order_id),0) OR
        NEW.previous_hash!=COALESCE((SELECT entry_hash FROM paper_order_events WHERE
        order_id=NEW.order_id ORDER BY sequence DESC LIMIT 1),
        'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855') BEGIN SELECT
        RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TABLE IF NOT EXISTS paper_execution_fills ( fill_id TEXT PRIMARY KEY NOT NULL,
        account_id TEXT NOT NULL, order_id TEXT NOT NULL REFERENCES paper_orders(order_id),
        position_id TEXT NOT NULL, ledger_sequence INTEGER NOT NULL, bar_observation_id TEXT NOT
        NULL, purpose TEXT NOT NULL CHECK(purpose IN ('open','reduce')), payload_json TEXT NOT
        NULL, payload_sha256 TEXT NOT NULL, FOREIGN KEY(account_id,ledger_sequence) REFERENCES
        paper_ledger(account_id,sequence), UNIQUE(order_id,bar_observation_id,purpose) )""",
    """CREATE TABLE IF NOT EXISTS paper_lots ( lot_id TEXT NOT NULL, account_id TEXT NOT NULL,
        position_id TEXT NOT NULL, version INTEGER NOT NULL CHECK(version>=1), ledger_sequence
        INTEGER NOT NULL, payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL, PRIMARY
        KEY(lot_id,version), FOREIGN KEY(account_id,ledger_sequence) REFERENCES
        paper_ledger(account_id,sequence) )""",
    """CREATE TRIGGER IF NOT EXISTS paper_execution_fills_no_update BEFORE UPDATE ON
        paper_execution_fills BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_execution_fills_no_delete BEFORE DELETE ON
        paper_execution_fills BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_lots_no_update BEFORE UPDATE ON paper_lots BEGIN
        SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_lots_no_delete BEFORE DELETE ON paper_lots BEGIN
        SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_fills_no_duplicate BEFORE INSERT ON
        paper_execution_fills WHEN EXISTS(SELECT 1 FROM paper_execution_fills WHERE
        fill_id=NEW.fill_id OR (order_id=NEW.order_id AND
        bar_observation_id=NEW.bar_observation_id AND purpose=NEW.purpose)) BEGIN SELECT
        RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_fills_owner BEFORE INSERT ON paper_execution_fills
        WHEN NOT EXISTS(SELECT 1 FROM paper_orders WHERE order_id=NEW.order_id AND
        account_id=NEW.account_id AND json_extract(frozen_json,'$.position_id')=NEW.position_id)
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_lots_no_duplicate BEFORE INSERT ON paper_lots WHEN
        EXISTS(SELECT 1 FROM paper_lots WHERE lot_id=NEW.lot_id AND version=NEW.version) BEGIN
        SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_lots_append_only BEFORE INSERT ON paper_lots WHEN
        NEW.version!=COALESCE((SELECT MAX(version)+1 FROM paper_lots WHERE lot_id=NEW.lot_id),1)
        BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_order_events_ledger_owner BEFORE INSERT ON
        paper_order_events WHEN NOT EXISTS(SELECT 1 FROM paper_orders o JOIN paper_ledger l ON
        l.account_id=o.account_id WHERE o.order_id=NEW.order_id AND
        l.sequence=NEW.ledger_sequence AND l.recorded_at<=NEW.recorded_at) OR
        json_extract(NEW.payload_json,'$.state.order_id')!=NEW.order_id OR
        json_extract(NEW.payload_json,'$.state.version')!=NEW.sequence+1 OR
        json_extract(NEW.payload_json,'$.state.requested_contracts')!= (SELECT
        json_extract(frozen_json,'$.command.requested_contracts') FROM paper_orders WHERE
        order_id=NEW.order_id) BEGIN SELECT RAISE(ABORT,'replay_mismatch'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_lots_owner BEFORE INSERT ON paper_lots WHEN NOT
        EXISTS(SELECT 1 FROM paper_execution_fills f WHERE
        f.fill_id=json_extract(NEW.payload_json,'$.opening_fill_id') AND
        f.account_id=NEW.account_id AND f.position_id=NEW.position_id AND f.purpose='open') OR
        EXISTS(SELECT 1 FROM paper_lots l WHERE l.lot_id=NEW.lot_id AND
        (l.account_id!=NEW.account_id OR l.position_id!=NEW.position_id OR
        json_extract(l.payload_json,'$.opening_fill_id')!=
        json_extract(NEW.payload_json,'$.opening_fill_id'))) BEGIN SELECT
        RAISE(ABORT,'replay_mismatch'); END""",
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("订单和资金事实不可删除；回滚代码时保留四张表。")
