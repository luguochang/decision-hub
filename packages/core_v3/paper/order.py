"""显式用户确认才产生PAPER订单；预留不扣费、不伪开仓。"""

from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime

from packages.core_v3.paper import order_storage, order_transactions, storage
from packages.core_v3.paper.account import PaperAccountStore
from packages.core_v3.paper.ledger import entry_row, order_entry
from packages.core_v3.paper.models import decimal_text, number, utc
from packages.core_v3.paper.order_models import (
    ConfirmPaperOrder,
    PaperOrder,
    uuid_text,
)
from packages.core_v3.paper.order_schema import SCHEMA_STATEMENTS
from packages.core_v3.paper.order_validation import (
    freeze_order,
    published_plan,
    reject,
)
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.artifacts import ArtifactStore


class OrderService:
    def __init__(
        self,
        accounts: PaperAccountStore,
        *,
        artifacts: ArtifactStore,
        reports: ReportStore,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.accounts, self.artifacts, self.reports, self.clock = (
            accounts,
            artifacts,
            reports,
            clock,
        )
        self.db_path = accounts.db_path
        if artifacts.db_path != self.db_path or reports.db_path != self.db_path:
            raise ValueError("订单、账户、原件和报告必须使用同一显式数据库。")
        with closing(storage.connect(self.db_path)) as db, db:
            for statement in SCHEMA_STATEMENTS:
                db.execute(statement)

    def get(self, order_id: str, *, account_id: str) -> PaperOrder | None:
        with closing(storage.connect(self.db_path)) as db, db:
            db.execute("BEGIN")
            order = order_storage.read_order(db, order_id)
            if order is not None and order.frozen.command.account_id != account_id:
                raise reject("paper_order_foreign_account")
            if order is not None and storage.read_account(db, account_id) is None:
                raise reject("paper_account_missing")
            return order

    def confirm(self, supplied: ConfirmPaperOrder) -> PaperOrder:
        command = ConfirmPaperOrder.model_validate(
            supplied.model_dump(mode="python", warnings="error")
        )
        now = utc(self.clock())
        existing = self.get(command.order_id, account_id=command.account_id)
        if existing is not None:
            if existing.frozen.command != command:
                raise reject("paper_order_command_conflict")
            return existing
        frozen = freeze_order(self.artifacts, self.reports, command, now)
        with closing(storage.connect(self.db_path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = order_storage.read_order(db, command.order_id)
            if existing is not None:
                if existing.frozen.command != command:
                    raise reject("paper_order_command_conflict")
                return existing
            order_transactions.unused_command(db, command.command_id)
            published_plan(self.reports, command, now)
            return order_transactions.confirm_order(db, frozen, self.artifacts)

    def cancel(self, order_id: str, *, account_id: str, command_id: str) -> PaperOrder:
        uuid_text(command_id)
        now = utc(self.clock())
        with closing(storage.connect(self.db_path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            order = order_storage.read_order(db, order_id)
            if order is None or order.frozen.command.account_id != account_id:
                raise reject("paper_order_missing_or_foreign_account")
            old = db.execute(
                "SELECT order_id,payload_json FROM paper_order_events WHERE operation_id=?",
                (command_id,),
            ).fetchone()
            if old is not None:
                if old[0] != order_id or command_id == order.frozen.command.command_id:
                    raise reject("paper_command_used")
                return order
            if (
                order.status not in {"queued", "triggered", "cancelled"}
                or now < order.event.recorded_at
            ):
                raise reject("paper_order_not_cancellable")
            order_transactions.unused_command(db, command_id)
            account = order_transactions.checked_account(db, account_id, now)
            ledger_seq = account.ledger_sequence
            if number(order.reserved):
                entry = order_entry(
                    account,
                    operation_id=command_id,
                    order_id=order_id,
                    reserve_delta=decimal_text(number(order.reserved).copy_negate()),
                    recorded_at=now,
                )
                db.execute("INSERT INTO paper_ledger VALUES (?,?,?,?,?,?,?,?)", entry_row(entry))
                ledger_seq = entry.sequence
            state = order.event.state.model_copy(
                update={"version": order.version + 1, "status": "cancelled", "reserved": "0"}
            )
            return order_storage.append_event(
                db,
                frozen=order.frozen,
                state=state,
                operation_id=command_id,
                kind="cancelled",
                ledger_sequence=ledger_seq,
                recorded_at=now,
                reason="explicit_cancel",
            )
