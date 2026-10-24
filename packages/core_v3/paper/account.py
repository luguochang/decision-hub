"""私有 PAPER 账户：SQLite 原子创建、历史快照读取，不执行任何订单。"""

from collections.abc import Callable, Mapping
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper import storage
from packages.core_v3.paper.ledger import LedgerEntry
from packages.core_v3.paper.models import PaperAccount, utc
from packages.core_v3.paper.position import PaperPosition, PositionMark
from packages.core_v3.paper.valuation import AccountValuation, value_account


class PaperAccountStore:
    def __init__(
        self,
        db_path: Path,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.db_path = db_path.resolve()
        self.clock = clock
        storage.initialize(self.db_path)

    def create_account(self, account_id: str, *, command_id: str) -> PaperAccount:
        with closing(storage.connect(self.db_path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return storage.create_account(db, account_id, command_id, self.clock)

    def get_account(self, account_id: str, *, as_of: datetime | None = None) -> PaperAccount | None:
        with closing(storage.connect(self.db_path)) as db, db:
            db.execute("BEGIN")
            return storage.read_account(db, account_id, as_of=as_of)

    def ledger(self, account_id: str) -> tuple[LedgerEntry, ...]:
        with closing(storage.connect(self.db_path)) as db, db:
            db.execute("BEGIN")
            identity = storage.read_identity(db, account_id)
            if identity is None:
                raise storage.invalid(account_id, "account_not_found")
            return storage.read_ledger(db, identity)

    def positions(
        self,
        account_id: str,
        *,
        include_closed: bool = False,
        as_of: datetime | None = None,
    ) -> tuple[PaperPosition, ...]:
        with closing(storage.connect(self.db_path)) as db, db:
            db.execute("BEGIN")
            account = storage.read_account(db, account_id, as_of=as_of)
            if account is None:
                raise storage.invalid(account_id, "account_not_found")
            boundary = None if as_of is None else utc(as_of)
            if boundary is not None and boundary < account.created_at:
                raise storage.invalid(account_id, "account_not_created_yet")
            return storage.read_positions(
                db, account, as_of=boundary, include_closed=include_closed
            )

    def get_position(self, account_id: str, position_id: str) -> PaperPosition:
        for position in self.positions(account_id, include_closed=True):
            if position.position_id == position_id:
                return position
        raise CoreError(
            ErrorCode.PAPER_POSITION_NOT_FOUND,
            "PAPER 持仓不存在。",
            account_id=account_id,
            position_id=position_id,
        )

    def value_account(
        self,
        account_id: str,
        marks: Mapping[str, PositionMark],
        *,
        as_of: datetime,
    ) -> AccountValuation:
        boundary = utc(as_of)
        with closing(storage.connect(self.db_path)) as db, db:
            db.execute("BEGIN")
            account = storage.read_account(db, account_id, as_of=boundary)
            if account is None:
                raise storage.invalid(account_id, "account_not_found")
            positions = storage.read_positions(db, account, as_of=boundary, include_closed=False)
            return value_account(account, positions, marks, as_of=boundary)
